// Personal Agent desktop shell.
//
// The window is a React app that talks straight to the core over a loopback WebSocket
// (ws://127.0.0.1:47810). This shell only does what a web page cannot:
//   * hands the page the core's loopback token (a file only this user can read),
//   * starts the core when it is not running,
//   * a tray icon, and the push-to-talk key (held = listening) as a global shortcut,
//   * opens a short list of safe external URLs (System Settings panes, https links),
//   * places the notch (a small always-on-top pill, notch.html) top-centre under the menu bar, sizes it as the
//     page asks, and remembers whether the user hid it.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::path::PathBuf;
use std::process::Command;

use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, WebviewWindow, WindowEvent};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

const CORE_LABEL: &str = "com.personalagent.core";
const NOTCH: &str = "notch";
// What the notch page may ask for (logical px): its resting pill is 236 x 52 with its frame, an approval card at most
// about 416 x 330. Anything outside this is a page bug, not a reason to cover the screen.
const NOTCH_MIN: (f64, f64) = (120.0, 32.0);
const NOTCH_MAX: (f64, f64) = (640.0, 480.0);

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

fn reveal_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

/// The notch was clicked (anywhere but a button): bring the main window forward.
#[tauri::command]
fn show_main(app: AppHandle) {
    reveal_main(&app);
}

// ---- the notch -------------------------------------------------------------------------------------------------

/// Size the notch window (logical px) and keep it centred on the primary monitor, at the top of its work area: on
/// macOS just below the menu bar (and the camera notch inside it), on Windows at the top of the screen. The centre
/// comes from the whole screen, not the work area, which a Dock on the left or right would push off the notch.
fn place_notch(window: &WebviewWindow, width: f64, height: f64) -> tauri::Result<()> {
    let width = width.clamp(NOTCH_MIN.0, NOTCH_MAX.0);
    let height = height.clamp(NOTCH_MIN.1, NOTCH_MAX.1);
    let monitor = match window.primary_monitor()? {
        Some(m) => Some(m),
        None => window.current_monitor()?,
    };
    let Some(monitor) = monitor else {
        return window.set_size(tauri::LogicalSize::new(width, height));
    };
    // Monitor geometry is in physical pixels; the page speaks logical ones.
    let scale = monitor.scale_factor();
    let screen_x = monitor.position().x;
    let screen_w = monitor.size().width as i32;
    let w = (width * scale).round() as u32;
    let h = (height * scale).round() as u32;
    let x = screen_x + (screen_w - w as i32) / 2;
    let y = monitor.work_area().position.y;
    // Position, then size: the page draws the pill centred, so a size change on a frame between the two shifts it
    // by half the change at most, for that one frame.
    window.set_position(PhysicalPosition::new(x, y))?;
    window.set_size(PhysicalSize::new(w, h))
}

/// The notch page's box changed (resting pill, reply line, approval card): resize, still centred.
#[tauri::command]
fn notch_resize(app: AppHandle, width: f64, height: f64) -> Result<(), String> {
    if !width.is_finite() || !height.is_finite() {
        return Err("bad size".into());
    }
    let window = app.get_webview_window(NOTCH).ok_or("no notch window")?;
    place_notch(&window, width, height).map_err(|e| e.to_string())
}

/// Whether the user hid the notch from the tray: `<app support>/notch.json`, `{"hidden": true}`. Missing or
/// unreadable means shown.
fn notch_pref_path() -> Option<PathBuf> {
    app_support().map(|dir| dir.join("notch.json"))
}

fn notch_hidden() -> bool {
    notch_pref_path()
        .and_then(|p| std::fs::read_to_string(p).ok())
        .and_then(|text| serde_json::from_str::<serde_json::Value>(&text).ok())
        .and_then(|v| v.get("hidden").and_then(|h| h.as_bool()))
        .unwrap_or(false)
}

fn save_notch_hidden(hidden: bool) {
    let Some(path) = notch_pref_path() else { return };
    if let Some(dir) = path.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let _ = std::fs::write(&path, serde_json::json!({ "hidden": hidden }).to_string());
}

/// Show the notch without taking the keyboard from whatever has it: showing a window on macOS makes it key unless
/// it cannot become key, so it is made unfocusable for the moment it appears. A click still focuses it afterwards
/// (its buttons are reachable with Tab once the user is in it).
fn show_notch(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(NOTCH) {
        let size = window
            .inner_size()
            .ok()
            .zip(window.scale_factor().ok())
            .map(|(s, k)| (s.width as f64 / k, s.height as f64 / k))
            .unwrap_or((236.0, 52.0));
        let _ = place_notch(&window, size.0, size.1);
        let _ = window.set_focusable(false);
        let _ = window.show();
        let _ = window.set_focusable(true);
    }
}

fn hide_notch(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(NOTCH) {
        let _ = window.hide();
    }
}

fn notch_menu_text(hidden: bool) -> &'static str {
    if hidden {
        "Show notch"
    } else {
        "Hide notch"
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
        .invoke_handler(tauri::generate_handler![
            core_token,
            core_start,
            open_external,
            show_main,
            notch_resize
        ])
        .setup(move |app| {
            let hidden = notch_hidden();
            let show = MenuItem::with_id(app, "show", "Show Personal Agent", true, None::<&str>)?;
            let notch_item = MenuItem::with_id(app, "notch", notch_menu_text(hidden), true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &notch_item, &quit])?;
            let toggle_item = notch_item.clone();
            let mut tray = TrayIconBuilder::new()
                .tooltip("Personal Agent")
                .menu(&menu)
                .on_menu_event(move |app, event| match event.id.as_ref() {
                    "show" => reveal_main(app),
                    "notch" => {
                        let visible = app
                            .get_webview_window(NOTCH)
                            .and_then(|w| w.is_visible().ok())
                            .unwrap_or(false);
                        if visible {
                            hide_notch(app);
                        } else {
                            show_notch(app);
                        }
                        save_notch_hidden(visible);
                        let _ = toggle_item.set_text(notch_menu_text(visible));
                    }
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
            if !hidden {
                show_notch(app.handle());
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            // Closing a window hides it; the agent keeps running from the tray. (The notch has no close button; the
            // tray's "Hide notch" is how it goes away and stays away.)
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running Personal Agent");
}
