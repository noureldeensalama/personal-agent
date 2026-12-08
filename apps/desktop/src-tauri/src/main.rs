// Personal Agent desktop shell.
//
// The window is a React app that talks straight to the core over a loopback WebSocket
// (ws://127.0.0.1:47810). This shell only does what a web page cannot:
//   * hands the page the core's loopback token (a file only this user can read),
//   * starts the core when it is not running,
//   * a tray icon, and the push-to-talk key (held = listening) as a global shortcut,
//   * opens a short list of safe external URLs (System Settings panes, https links).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::path::PathBuf;
use std::process::Command;

use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Emitter, Manager, WindowEvent};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

const CORE_LABEL: &str = "com.personalagent.core";

fn app_support() -> Option<PathBuf> {
    if let Ok(dir) = std::env::var("PA_APP_SUPPORT") {
        if !dir.is_empty() {
            return Some(PathBuf::from(dir));
        }
    }
    if cfg!(target_os = "macos") {
        dirs::home_dir().map(|h| h.join("Library/Application Support/PersonalAgent"))
    } else if cfg!(target_os = "windows") {
        dirs::data_local_dir().map(|d| d.join("PersonalAgent"))
    } else {
        dirs::data_local_dir().map(|d| d.join("PersonalAgent"))
    }
}

/// The core writes a fresh loopback token at every start; the page needs it to authenticate.
#[tauri::command]
fn core_token() -> Result<String, String> {
    let path = app_support()
        .ok_or("no app support folder")?
        .join("run")
        .join("ws-token");
    std::fs::read_to_string(&path)
        .map(|t| t.trim().to_string())
        .map_err(|_| "The core is not running yet.".to_string())
}

/// Ask the OS to start the core (macOS: its launch agent; Windows: the installed script).
#[tauri::command]
fn core_start() -> Result<(), String> {
    if cfg!(target_os = "macos") {
        let uid = Command::new("id")
            .arg("-u")
            .output()
            .map_err(|e| e.to_string())?;
        let uid = String::from_utf8_lossy(&uid.stdout).trim().to_string();
        let status = Command::new("launchctl")
            .args(["kickstart", &format!("gui/{uid}/{CORE_LABEL}")])
            .status()
            .map_err(|e| e.to_string())?;
        if status.success() {
            Ok(())
        } else {
            Err("Could not start the core. Run ./install.sh again.".into())
        }
    } else if cfg!(target_os = "windows") {
        let home = dirs::home_dir().ok_or("no home folder")?.join(".personal-agent");
        let python = home.join("hermes").join("venv").join("Scripts").join("pythonw.exe");
        let server = home.join("app").join("core").join("server.py");
        Command::new(python)
            .arg(server)
            .spawn()
            .map(|_| ())
            .map_err(|_| "Could not start the core. Run install.ps1 again.".to_string())
    } else {
        Err("Start the core with: pa start".into())
    }
}

/// Open a System Settings pane or an https link in the default app. Anything else is refused.
#[tauri::command]
fn open_external(url: String) -> Result<(), String> {
    let allowed = url.starts_with("https://")
        || url.starts_with("x-apple.systempreferences:")
        || url.starts_with("ms-settings:");
    if !allowed {
        return Err("refused".into());
    }
    let result = if cfg!(target_os = "macos") {
        Command::new("open").arg(&url).status()
    } else if cfg!(target_os = "windows") {
        Command::new("cmd").args(["/C", "start", "", &url]).status()
    } else {
        Command::new("xdg-open").arg(&url).status()
    };
    result.map(|_| ()).map_err(|e| e.to_string())
}

fn show_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn talk_shortcut() -> Shortcut {
    // Option+Space on macOS, Alt+Space elsewhere: hold to talk, release to send.
    Shortcut::new(Some(Modifiers::ALT), Code::Space)
}

fn main() {
    let talk = talk_shortcut();
    tauri::Builder::default()
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(move |app, shortcut, event| {
                    if shortcut == &talk {
                        let state = match event.state() {
                            ShortcutState::Pressed => "down",
                            ShortcutState::Released => "up",
                        };
                        let _ = app.emit("ptt", state);
                    }
                })
                .build(),
        )
        .invoke_handler(tauri::generate_handler![core_token, core_start, open_external])
        .setup(move |app| {
            let show = MenuItem::with_id(app, "show", "Show Personal Agent", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &quit])?;
            let mut tray = TrayIconBuilder::new()
                .tooltip("Personal Agent")
                .menu(&menu)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => show_main(app),
                    "quit" => app.exit(0),
                    _ => {}
                });
            if let Some(icon) = app.default_window_icon() {
                tray = tray.icon(icon.clone());
            }
            tray.build(app)?;
            if let Err(err) = app.global_shortcut().register(talk_shortcut()) {
                eprintln!("push-to-talk key unavailable: {err}");
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            // Closing the window hides it; the agent keeps running from the tray.
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running Personal Agent");
}
