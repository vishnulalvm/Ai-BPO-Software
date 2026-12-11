//! Opsdesk for the desktop: the web app (`apps/web`) in a window of its own.
//!
//! This file only starts the plugins the web app uses and brings the window back when the system asks.
//! What the app does on the computer (the tray, notifications, links, closing to the tray) is written in
//! `apps/web/src/platform/desktop.ts`, where it is tested. What the window may ask of the computer is
//! listed in `capabilities/main.json`.

// No console window beside the app on Windows.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use tauri::{AppHandle, Manager, Runtime};

/// Brings the window back: from the tray, from minimized, from behind other windows.
fn show_main<R: Runtime>(app: &AppHandle<R>) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn main() {
    let app = tauri::Builder::default()
        // First: a second start hands over to the app that runs already, and ends. With an opsdesk://
        // link (Windows starts the program again to deliver one), the link goes to the deep-link plugin.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            show_main(app);
        }))
        .plugin(tauri_plugin_deep_link::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_autostart::Builder::new().build())
        .plugin(tauri_plugin_opener::init())
        .build(tauri::generate_context!())
        .expect("Opsdesk could not start");

    app.run(|_app, _event| {
        // A click on the icon in the Dock while the window is closed. (In a block: Rust takes no
        // attribute on an `if` itself.)
        #[cfg(target_os = "macos")]
        {
            if let tauri::RunEvent::Reopen {
                has_visible_windows: false,
                ..
            } = _event
            {
                show_main(_app);
            }
        }
    });
}
