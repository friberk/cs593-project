//! MAGE desktop shell: a thin Tauri window over the local engine. The decisions live in
//! `lifecycle`, `app_menu` and `tray` as pure, unit-tested data, and engine supervision in
//! `engine`; this file only maps Tauri's events onto them and carries out the returned actions.

mod app_menu;
mod commands;
#[cfg(test)]
mod config_tests;
mod engine;
mod lifecycle;
mod tray;

use std::sync::{Mutex, PoisonError};

use tauri::{AppHandle, Emitter, Manager, RunEvent, Runtime, Window, WindowEvent};
use tauri_plugin_window_state::{AppHandleExt, StateFlags};

use engine::Supervision;
use engine::state::{EngineStatus, SharedStatus};
use lifecycle::{
    MenuAction, RunAction, RunEventKind, WindowAction, WindowEventKind, on_menu_item, on_run_event,
    on_window_event,
};

const MAIN_WINDOW: &str = "main";
/// Emitted with `{ state, reason }` whenever the engine's status changes.
const ENGINE_EVENT: &str = "engine://state";

/// The window state worth restoring. Visibility is excluded: a window hidden on close must not
/// make the next launch start hidden.
const SAVED_STATE: StateFlags = StateFlags::all().difference(StateFlags::VISIBLE);

pub fn run() {
    let builder = tauri::Builder::default()
        // Single-instance must be registered first.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            show_main(app);
        }))
        // The native folder picker of the add-repository dialog; `dialog:allow-open` is the one
        // permission the main window holds.
        .plugin(tauri_plugin_dialog::init())
        .plugin(
            tauri_plugin_window_state::Builder::default()
                .with_state_flags(SAVED_STATE)
                .build(),
        );
    // The WebDriver bridge for the desktop smoke tests (`mise run e2e:desktop`). It is compiled
    // into debug e2e builds only, never into a release build.
    #[cfg(all(debug_assertions, feature = "e2e"))]
    let builder = builder
        .plugin(tauri_plugin_wdio::init())
        .plugin(tauri_plugin_wdio_webdriver::init());
    builder
        .menu(app_menu::build)
        .on_menu_event(|app, event| match on_menu_item(event.id().as_ref()) {
            Some(MenuAction::ShowMain) => show_main(app),
            Some(MenuAction::Quit) => app.exit(0),
            None => {}
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event
                && on_window_event(&window_event_kind(event)) == WindowAction::HideAndSaveState
            {
                api.prevent_close();
                hide_and_save_state(window);
            }
        })
        .invoke_handler(tauri::generate_handler![commands::engine_connection])
        .setup(|app| {
            tray::build(app.handle())?;
            start_engine_supervision(app.handle())?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building the MAGE desktop shell")
        .run(|app, event| {
            match on_run_event(&run_event_kind(&event)) {
                RunAction::ShowMain => show_main(app),
                RunAction::StopEngine => stop_engine_supervision(app),
                // `AllowExit` deliberately means "never call `prevent_exit`".
                RunAction::AllowExit | RunAction::None => {}
            }
        });
}

/// The running supervisor, taken out once on exit.
struct EngineSupervision(Mutex<Option<Supervision>>);

fn start_engine_supervision<R: Runtime>(app: &AppHandle<R>) -> tauri::Result<()> {
    let shared = SharedStatus::default();
    app.manage(shared.clone());
    // MAGE keeps machine-global daemon state under `~/.mage`.
    let base = app.path().home_dir()?.join(".mage");
    let attach_only =
        engine::attach_only_from(std::env::var("MAGE_ENGINE_ATTACH_ONLY").ok().as_deref());
    let announcer = app.clone();
    let supervision = Supervision::start(
        move || engine::real_supervisor(&base, attach_only),
        engine::TICK_EVERY,
        shared,
        move |status: &EngineStatus| {
            report(
                "announce the engine state",
                announcer.emit(ENGINE_EVENT, status.event()),
            );
        },
    );
    app.manage(EngineSupervision(Mutex::new(Some(supervision))));
    Ok(())
}

fn stop_engine_supervision<R: Runtime>(app: &AppHandle<R>) {
    let supervision = app.try_state::<EngineSupervision>().and_then(|state| {
        state
            .0
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .take()
    });
    if let Some(supervision) = supervision {
        supervision.shutdown();
    }
}

fn window_event_kind(event: &WindowEvent) -> WindowEventKind {
    match event {
        WindowEvent::CloseRequested { .. } => WindowEventKind::CloseRequested,
        _ => WindowEventKind::Other,
    }
}

fn run_event_kind(event: &RunEvent) -> RunEventKind {
    match event {
        #[cfg(target_os = "macos")]
        RunEvent::Reopen {
            has_visible_windows,
            ..
        } => RunEventKind::Reopen {
            has_visible_windows: *has_visible_windows,
        },
        RunEvent::ExitRequested { code, .. } => RunEventKind::ExitRequested { code: *code },
        RunEvent::Exit => RunEventKind::Exit,
        _ => RunEventKind::Other,
    }
}

fn show_main<R: Runtime>(app: &AppHandle<R>) {
    if let Some(window) = app.get_webview_window(MAIN_WINDOW) {
        // Best effort: report a failure and carry on with the next step.
        report("show the window", window.show());
        report("unminimize the window", window.unminimize());
        report("focus the window", window.set_focus());
    }
}

fn hide_and_save_state<R: Runtime>(window: &Window<R>) {
    // Save before hiding so the stored geometry is the visible window's.
    report(
        "save the window state",
        window.app_handle().save_window_state(SAVED_STATE),
    );
    report("hide the window", window.hide());
}

fn report<E: std::fmt::Display>(what: &str, result: Result<(), E>) {
    if let Err(e) = result {
        eprintln!("mage-desktop: failed to {what}: {e}");
    }
}
