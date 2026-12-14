//! The engine's discovery file, `engine.json`, read as data.

use std::fmt;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Deserializer};

/// A running engine's address and credentials, as it wrote them to `engine.json`.
#[derive(Clone, PartialEq, Eq, Deserialize)]
pub struct Discovery {
    pub url: String,
    pub port: u16,
    pub pid: u32,
    pub token: String,
    pub version: String,
    pub started_at: String,
    /// Present but possibly `null`. A custom deserializer keeps a *missing* key an error, which
    /// serde would otherwise quietly read as `None`.
    #[serde(deserialize_with = "present_option")]
    pub repo_root: Option<String>,
    pub profile: String,
}

fn present_option<'de, D: Deserializer<'de>>(d: D) -> Result<Option<String>, D::Error> {
    Option::deserialize(d)
}

impl fmt::Debug for Discovery {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Discovery")
            .field("url", &self.url)
            .field("port", &self.port)
            .field("pid", &self.pid)
            .field("token", &"<redacted>")
            .field("version", &self.version)
            .field("started_at", &self.started_at)
            .field("repo_root", &self.repo_root)
            .field("profile", &self.profile)
            .finish()
    }
}

/// Reads `engine.json`. `None` for a missing or unreadable file, bad JSON, a missing key, or a
/// `url` that is not exactly `http://127.0.0.1:<port>`: the token must never leave loopback.
pub fn read(path: &Path) -> Option<Discovery> {
    let text = std::fs::read_to_string(path).ok()?;
    let found: Discovery = serde_json::from_str(&text).ok()?;
    (found.url == format!("http://127.0.0.1:{}", found.port)).then_some(found)
}

/// The supervisor's view of the discovery file.
pub trait DiscoveryReader {
    fn read(&self) -> Option<Discovery>;
}

/// Reads one `engine.json` afresh on every call.
pub struct FileDiscovery {
    path: PathBuf,
}

impl FileDiscovery {
    pub fn new(path: PathBuf) -> Self {
        Self { path }
    }
}

impl DiscoveryReader for FileDiscovery {
    fn read(&self) -> Option<Discovery> {
        read(&self.path)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{Value, json};

    fn full() -> Value {
        json!({
            "url": "http://127.0.0.1:51234",
            "port": 51234,
            "pid": 4321,
            "token": "secret-token",
            "version": "0.1.0",
            "started_at": "2026-10-28T09:00:00Z",
            "repo_root": "/Users/alice/My Projects/mage toolkit",
            "profile": "dev"
        })
    }

    fn write(dir: &tempfile::TempDir, value: &Value) -> std::path::PathBuf {
        let path = dir.path().join("engine.json");
        std::fs::write(&path, value.to_string()).unwrap();
        path
    }

    #[test]
    fn discovery_reads_every_key() {
        let dir = tempfile::tempdir().unwrap();
        let found = read(&write(&dir, &full())).expect("a complete file reads");
        assert_eq!(found.url, "http://127.0.0.1:51234");
        assert_eq!(found.port, 51234);
        assert_eq!(found.pid, 4321);
        assert_eq!(found.token, "secret-token");
        assert_eq!(found.version, "0.1.0");
        assert_eq!(found.started_at, "2026-10-28T09:00:00Z");
        assert_eq!(
            found.repo_root.as_deref(),
            Some("/Users/alice/My Projects/mage toolkit")
        );
        assert_eq!(found.profile, "dev");
    }

    #[test]
    fn discovery_tolerates_extra_keys() {
        let dir = tempfile::tempdir().unwrap();
        let mut value = full();
        value["added_later"] = json!({"nested": true});
        assert!(read(&write(&dir, &value)).is_some());
    }

    #[test]
    fn discovery_missing_keys_is_none() {
        let dir = tempfile::tempdir().unwrap();
        for key in [
            "url",
            "port",
            "pid",
            "token",
            "version",
            "started_at",
            "repo_root",
            "profile",
        ] {
            let mut value = full();
            value.as_object_mut().unwrap().remove(key);
            assert!(read(&write(&dir, &value)).is_none(), "without {key}");
        }
    }

    #[test]
    fn discovery_accepts_a_null_repo_root() {
        let dir = tempfile::tempdir().unwrap();
        let mut value = full();
        value["repo_root"] = Value::Null;
        assert_eq!(read(&write(&dir, &value)).unwrap().repo_root, None);
    }

    #[test]
    fn discovery_missing_file_or_bad_json_is_none() {
        let dir = tempfile::tempdir().unwrap();
        assert!(read(&dir.path().join("engine.json")).is_none());
        let path = dir.path().join("engine.json");
        std::fs::write(&path, "{\"url\": ").unwrap();
        assert!(read(&path).is_none());
    }

    #[test]
    fn discovery_rejects_a_url_off_loopback_or_off_its_port() {
        // The token is only ever sent to the engine's own loopback port.
        let dir = tempfile::tempdir().unwrap();
        for url in [
            "http://example.com:51234",
            "http://localhost:51234",
            "https://127.0.0.1:51234",
            "http://127.0.0.1:51235",
            "http://127.0.0.1:51234/elsewhere",
        ] {
            let mut value = full();
            value["url"] = json!(url);
            assert!(read(&write(&dir, &value)).is_none(), "{url}");
        }
    }

    #[test]
    fn debug_output_never_shows_the_token() {
        let dir = tempfile::tempdir().unwrap();
        let found = read(&write(&dir, &full())).unwrap();
        let shown = format!("{found:?}");
        assert!(!shown.contains("secret-token"), "{shown}");
        assert!(shown.contains("51234"), "{shown}");
    }

    #[test]
    fn the_file_reader_reads_its_path_on_every_call() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("engine.json");
        let reader = FileDiscovery::new(path.clone());
        assert!(reader.read().is_none());
        write(&dir, &full());
        assert_eq!(reader.read().unwrap().pid, 4321);
    }
}
