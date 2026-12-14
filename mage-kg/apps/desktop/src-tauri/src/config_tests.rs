//! Guards on the shipped configuration files, read as data.

use serde_json::Value;

fn json(text: &str) -> Value {
    serde_json::from_str(text).expect("config file is valid JSON")
}

fn conf() -> Value {
    json(include_str!("../tauri.conf.json"))
}

fn main_window(conf: &Value) -> &Value {
    let windows = conf["app"]["windows"].as_array().expect("app.windows");
    assert_eq!(windows.len(), 1, "exactly one window");
    &windows[0]
}

#[test]
fn csp_is_pinned() {
    let expected = "default-src 'self'; \
        connect-src 'self' ipc: http://ipc.localhost http://127.0.0.1:*; \
        img-src 'self' data: blob:; \
        style-src 'self' 'unsafe-inline'; \
        font-src 'self' data:";
    assert_eq!(conf()["app"]["security"]["csp"], expected);
}

#[test]
fn title_bar_is_integrated() {
    let conf = conf();
    let window = main_window(&conf);
    assert_eq!(window["label"], "main");
    assert_eq!(window["title"], "MAGE");
    assert_eq!(window["titleBarStyle"], "Overlay");
    assert_eq!(window["hiddenTitle"], true);
    assert_eq!(window["trafficLightPosition"]["x"], 16);
    assert_eq!(window["trafficLightPosition"]["y"], 26);
}

#[test]
fn window_has_the_pinned_size() {
    let conf = conf();
    let window = main_window(&conf);
    assert_eq!(window["width"], 1440);
    assert_eq!(window["height"], 900);
    assert_eq!(window["minWidth"], 800);
    assert_eq!(window["minHeight"], 560);
}

#[test]
fn the_main_capability_grants_only_what_the_ui_calls() {
    // The UI listens for `engine://state`, drags and zooms through its title bar, and opens the native
    // folder picker; nothing else.
    // `core:default` would add every menu, tray, image and path command, and window-state runs
    // from Rust only. App commands (`engine_connection`) need no permission.
    let capability = json(include_str!("../capabilities/main.json"));
    assert_eq!(capability["windows"], serde_json::json!(["main"]));
    assert_eq!(
        capability["permissions"],
        serde_json::json!([
            "core:event:default",
            "core:window:allow-start-dragging",
            "core:window:allow-internal-toggle-maximize",
            "dialog:allow-open"
        ])
    );
}

#[test]
fn the_dialog_permission_is_open_only() {
    // `dialog:default` would add save, message, ask and confirm; the UI only picks a folder.
    let capability = json(include_str!("../capabilities/main.json"));
    let dialog: Vec<&str> = capability["permissions"]
        .as_array()
        .expect("permissions")
        .iter()
        .filter_map(Value::as_str)
        .filter(|permission| permission.starts_with("dialog:"))
        .collect();
    assert_eq!(dialog, ["dialog:allow-open"]);
}

#[test]
fn global_tauri_is_off_and_there_is_no_dev_csp() {
    let conf = conf();
    assert_eq!(conf["app"]["withGlobalTauri"], false);
    // `devCsp` is never applied with `devUrl`, so it would be dead config.
    assert!(conf["app"]["security"].get("devCsp").is_none());
}

#[test]
fn build_paths_and_commands_are_pinned() {
    let conf = conf();
    let build = &conf["build"];
    assert_eq!(build["devUrl"], "http://localhost:5173");
    assert_eq!(build["frontendDist"], "../../web/dist");
    assert_eq!(build["beforeDevCommand"], "pnpm -C ../web dev");
    assert_eq!(build["beforeBuildCommand"], "pnpm -C ../web build");
}

#[test]
fn dev_identifier_is_separate() {
    assert_eq!(conf()["identifier"], "dev.mage.desktop");
    let dev = json(include_str!("../tauri.dev.conf.json"));
    assert_eq!(dev["identifier"], "dev.mage.desktop.dev");
    assert_eq!(e2e_conf()["identifier"], "dev.mage.desktop.e2e");
}

fn e2e_conf() -> Value {
    json(include_str!("../tauri.e2e.conf.json"))
}

/// The capability identifiers a config file lists for the app; none when it lists none.
fn listed_capabilities(conf: &Value) -> Vec<&str> {
    conf["app"]["security"]["capabilities"]
        .as_array()
        .map(|list| list.iter().filter_map(Value::as_str).collect())
        .unwrap_or_default()
}

#[test]
fn e2e_capability_is_only_in_the_e2e_config() {
    // The e2e capability opens the WebDriver bridge to the webview, so only the e2e build names it.
    let dev = json(include_str!("../tauri.dev.conf.json"));
    assert_eq!(listed_capabilities(&conf()), ["main"]);
    assert!(listed_capabilities(&dev).is_empty());
    assert_eq!(listed_capabilities(&e2e_conf()), ["main", "e2e"]);
}

#[test]
fn the_e2e_binary_has_its_own_name() {
    // An unbundled binary keeps its WebKit storage (theme, layout) under its executable name, so a
    // shared name would make an e2e run read and wipe the developer's `tauri dev` storage.
    let name = e2e_conf()["mainBinaryName"]
        .as_str()
        .expect("mainBinaryName")
        .to_owned();
    assert_eq!(name, "mage-desktop-e2e");
    assert_ne!(name, env!("CARGO_PKG_NAME"));
}

#[test]
fn the_e2e_frontend_is_built_into_its_own_folder() {
    // The engine serves apps/web/dist by default, so the e2e bundle, which carries the WebDriver
    // bridge, must never be written there.
    let e2e = e2e_conf();
    assert_eq!(e2e["build"]["frontendDist"], "../../web/dist-e2e");
    assert_ne!(
        e2e["build"]["frontendDist"],
        conf()["build"]["frontendDist"]
    );
    assert_eq!(
        e2e["build"]["beforeBuildCommand"],
        "VITE_E2E=1 pnpm -C ../web build --outDir dist-e2e"
    );
}

#[test]
fn global_tauri_is_on_only_in_the_e2e_config() {
    // The WebdriverIO service reaches the Tauri API through `window.__TAURI__`.
    assert_eq!(e2e_conf()["app"]["withGlobalTauri"], true);
    assert_eq!(conf()["app"]["withGlobalTauri"], false);
}

#[test]
fn the_e2e_capability_grants_the_webdriver_bridge_and_closing_seeing_and_quitting() {
    let capability = json(include_str!("../capabilities/e2e.json"));
    assert_eq!(capability["identifier"], "e2e");
    assert_eq!(capability["windows"], serde_json::json!(["main"]));
    assert_eq!(
        capability["permissions"],
        serde_json::json!([
            "wdio:default",
            "wdio-webdriver:default",
            "core:window:allow-close",
            "core:window:allow-is-visible",
            "core:app:allow-exit"
        ])
    );
}
