//! The commands the UI can invoke.

use tauri::State;

use crate::engine::state::{EngineConnection, SharedStatus};

/// Where the engine is and how to call it: `{ state, url, token, reason }`. Answers the latest
/// snapshot at once, and never waits on supervision.
#[tauri::command]
pub fn engine_connection(status: State<'_, SharedStatus>) -> EngineConnection {
    status.snapshot()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::engine::state::{EngineStatus, SharedStatus};
    use serde_json::{Value, json};
    use tauri::ipc::{CallbackFn, InvokeBody};
    use tauri::test::{INVOKE_KEY, get_ipc_response, mock_builder, mock_context, noop_assets};
    use tauri::webview::InvokeRequest;

    fn invoke_engine_connection(shared: SharedStatus) -> Value {
        let app = mock_builder()
            .manage(shared)
            .invoke_handler(tauri::generate_handler![engine_connection])
            .build(mock_context(noop_assets()))
            .unwrap();
        let webview = tauri::WebviewWindowBuilder::new(&app, "main", Default::default())
            .build()
            .unwrap();
        let response = get_ipc_response(
            &webview,
            InvokeRequest {
                cmd: "engine_connection".into(),
                callback: CallbackFn(0),
                error: CallbackFn(1),
                url: "tauri://localhost".parse().unwrap(),
                body: InvokeBody::default(),
                headers: Default::default(),
                invoke_key: INVOKE_KEY.to_string(),
            },
        );
        response.unwrap().deserialize().unwrap()
    }

    #[test]
    fn engine_connection_answers_the_current_snapshot() {
        let shared = SharedStatus::default();
        assert_eq!(
            invoke_engine_connection(shared.clone()),
            json!({"state": "starting", "url": null, "token": null, "reason": null})
        );
        shared.set(EngineStatus::failed("it broke".into()));
        assert_eq!(
            invoke_engine_connection(shared),
            json!({"state": "failed", "url": null, "token": null, "reason": "it broke"})
        );
    }
}
