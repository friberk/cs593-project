//! What the shell tells the UI about the engine: the `engine_connection` answer and the
//! `engine://state` event payload.

use std::fmt;
use std::sync::{Arc, PoisonError, RwLock};

use serde::Serialize;

use crate::engine::discovery::Discovery;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum EngineState {
    Starting,
    Running,
    Failed,
}

/// The engine as the UI sees it. `url` and `token` are set only while it is running, and `reason`
/// only when it failed.
#[derive(Clone, PartialEq, Eq, Serialize)]
pub struct EngineStatus {
    pub state: EngineState,
    pub url: Option<String>,
    pub token: Option<String>,
    pub reason: Option<String>,
}

/// The `engine_connection` command's answer: `{ state, url, token, reason }`.
pub type EngineConnection = EngineStatus;

/// The `engine://state` payload: `{ state, reason }`, never the token.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct EngineEvent {
    pub state: EngineState,
    pub reason: Option<String>,
}

impl EngineStatus {
    pub fn starting() -> Self {
        Self {
            state: EngineState::Starting,
            url: None,
            token: None,
            reason: None,
        }
    }

    pub fn running(engine: &Discovery) -> Self {
        Self {
            state: EngineState::Running,
            url: Some(engine.url.clone()),
            token: Some(engine.token.clone()),
            reason: None,
        }
    }

    pub fn failed(reason: String) -> Self {
        Self {
            state: EngineState::Failed,
            url: None,
            token: None,
            reason: Some(reason),
        }
    }

    pub fn event(&self) -> EngineEvent {
        EngineEvent {
            state: self.state,
            reason: self.reason.clone(),
        }
    }
}

impl fmt::Debug for EngineStatus {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("EngineStatus")
            .field("state", &self.state)
            .field("url", &self.url)
            .field("token", &self.token.as_ref().map(|_| "<redacted>"))
            .field("reason", &self.reason)
            .finish()
    }
}

/// The latest status, shared between the supervisor thread and the `engine_connection` command.
#[derive(Clone)]
pub struct SharedStatus(Arc<RwLock<EngineStatus>>);

impl Default for SharedStatus {
    fn default() -> Self {
        Self(Arc::new(RwLock::new(EngineStatus::starting())))
    }
}

impl SharedStatus {
    pub fn snapshot(&self) -> EngineStatus {
        // A writer cannot leave the status half-written, so a poisoned lock is still valid.
        self.0
            .read()
            .unwrap_or_else(PoisonError::into_inner)
            .clone()
    }

    pub fn set(&self, status: EngineStatus) {
        *self.0.write().unwrap_or_else(PoisonError::into_inner) = status;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::engine::discovery::Discovery;
    use serde_json::json;

    fn discovery() -> Discovery {
        serde_json::from_value(json!({
            "url": "http://127.0.0.1:51234", "port": 51234, "pid": 1, "token": "secret-token",
            "version": "0.1.0", "started_at": "2026-10-28T09:00:00Z", "repo_root": null,
            "profile": "dev"
        }))
        .unwrap()
    }

    #[test]
    fn starting_serialises_as_the_connection_contract() {
        assert_eq!(
            serde_json::to_value(EngineStatus::starting()).unwrap(),
            json!({"state": "starting", "url": null, "token": null, "reason": null})
        );
    }

    #[test]
    fn running_carries_the_engine_url_and_token() {
        assert_eq!(
            serde_json::to_value(EngineStatus::running(&discovery())).unwrap(),
            json!({
                "state": "running",
                "url": "http://127.0.0.1:51234",
                "token": "secret-token",
                "reason": null
            })
        );
    }

    #[test]
    fn failed_carries_only_its_reason() {
        assert_eq!(
            serde_json::to_value(EngineStatus::failed("it broke".into())).unwrap(),
            json!({"state": "failed", "url": null, "token": null, "reason": "it broke"})
        );
    }

    #[test]
    fn the_event_payload_is_state_and_reason() {
        let status = EngineStatus::failed("it broke".into());
        assert_eq!(
            serde_json::to_value(status.event()).unwrap(),
            json!({"state": "failed", "reason": "it broke"})
        );
        assert_eq!(
            serde_json::to_value(EngineStatus::running(&discovery()).event()).unwrap(),
            json!({"state": "running", "reason": null})
        );
    }

    #[test]
    fn debug_output_never_shows_the_token() {
        let shown = format!("{:?}", EngineStatus::running(&discovery()));
        assert!(!shown.contains("secret-token"), "{shown}");
        assert!(shown.contains("51234"), "{shown}");
    }

    #[test]
    fn shared_status_starts_as_starting_and_hands_out_the_latest_snapshot() {
        let shared = SharedStatus::default();
        assert_eq!(shared.snapshot(), EngineStatus::starting());
        let other = shared.clone();
        other.set(EngineStatus::running(&discovery()));
        assert_eq!(shared.snapshot(), EngineStatus::running(&discovery()));
    }
}
