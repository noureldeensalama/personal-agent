#!/usr/bin/env bash
# Personal Agent installer for macOS.
#
#   ./install.sh              install or update everything, then open the desktop app
#   ./install.sh --no-app     skip building the desktop app (core + Hermes only)
#   ./install.sh --voice      also install local voice (Kokoro / Piper / whisper.cpp; large download)
#
# What it does, and nothing else:
#   1. creates ~/.personal-agent (code, venvs, Hermes) and ~/Library/Application Support/PersonalAgent (state)
#   2. installs stock Hermes Agent at a pinned release into its own venv
#   3. installs the Personal Agent plugin into Personal Agent's own Hermes home
#   4. installs the core (it runs in the same venv) and renders its launch agent (com.personalagent.core)
#   5. builds and opens the desktop app
#
# It never reads or writes any other Hermes install, never runs `hermes gateway` / `hermes update`,
# and never stores an API key in a file: the desktop wizard puts your key in the macOS Keychain.
set -euo pipefail

HERMES_REPO="https://github.com/NousResearch/hermes-agent.git"
HERMES_TAG="v2026.9.24"
HERMES_COMMIT="f97608f178d1ffeca59860195ab7da295f7c8e5f"   # the tag's commit: a moved tag is refused
HERMES_EXTRAS="anthropic,computer-use,mcp"

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PA_HOME="${PA_HOME:-$HOME/.personal-agent}"
APP_SUPPORT="${PA_APP_SUPPORT:-$HOME/Library/Application Support/PersonalAgent}"
HERMES_DIR="$PA_HOME/hermes"
HERMES_HOME_DIR="$PA_HOME/hermes-home"
RUNTIME="$PA_HOME/app"
LAUNCH_AGENTS="$HOME/Library/LaunchAgents"
LABEL="com.personalagent.core"

BUILD_APP=1
WITH_VOICE=0
for arg in "$@"; do
  case "$arg" in
    --no-app) BUILD_APP=0 ;;
    --voice) WITH_VOICE=1 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

say()  { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mxx\033[0m %s\n' "$*" >&2; exit 1; }

# ---- 0. prerequisites ------------------------------------------------------------------------------------------
[ "$(uname -s)" = "Darwin" ] || die "This installer is for macOS. On Windows use install.ps1 (experimental)."
command -v git >/dev/null || die "git is missing. Install the Xcode command line tools: xcode-select --install"

if command -v uv >/dev/null; then
  UV="uv"
else
  die "uv is missing. Install it with: brew install uv   (or see https://docs.astral.sh/uv/)"
fi
PY_VERSION="3.12"   # Hermes supports 3.11-3.13; uv fetches this one if it is not installed

if [ "$BUILD_APP" = 1 ]; then
  command -v npm >/dev/null   || die "Node.js is missing (needed to build the desktop app): brew install node  — or rerun with --no-app"
  command -v cargo >/dev/null || die "Rust is missing (needed to build the desktop app): https://rustup.rs  — or rerun with --no-app"
fi

mkdir -p "$PA_HOME" "$APP_SUPPORT" "$APP_SUPPORT/logs" "$HERMES_HOME_DIR/plugins"
chmod 700 "$PA_HOME" "$APP_SUPPORT"

# ---- 1. stock Hermes Agent, pinned --------------------------------------------------------------------------------
if [ -d "$HERMES_DIR/.git" ]; then
  current="$(git -C "$HERMES_DIR" describe --tags --exact-match 2>/dev/null || echo none)"
  if [ "$current" != "$HERMES_TAG" ]; then
    say "Updating Hermes Agent to $HERMES_TAG"
    git -C "$HERMES_DIR" fetch --depth 1 origin tag "$HERMES_TAG"
    git -C "$HERMES_DIR" -c advice.detachedHead=false checkout "$HERMES_TAG"
  fi
else
  say "Downloading Hermes Agent $HERMES_TAG"
  git clone --depth 1 --branch "$HERMES_TAG" -c advice.detachedHead=false "$HERMES_REPO" "$HERMES_DIR"
fi

if [ "$(git -C "$HERMES_DIR" rev-parse HEAD)" != "$HERMES_COMMIT" ]; then
  die "Hermes $HERMES_TAG is not the expected commit ($HERMES_COMMIT). Refusing to install it."
fi

say "Installing Hermes into its own environment"
"$UV" venv --quiet --allow-existing --python "$PY_VERSION" "$HERMES_DIR/venv"
VIRTUAL_ENV="$HERMES_DIR/venv" "$UV" pip install --quiet -e "$HERMES_DIR[$HERMES_EXTRAS]"
# The plugin's own needs (Hermes refuses to load a plugin whose declared dependencies are missing), and the core's:
# it runs in the same environment.
VIRTUAL_ENV="$HERMES_DIR/venv" "$UV" pip install --quiet -r "$REPO/plugin/requirements.txt" -r "$REPO/core/requirements.txt"
PY="$HERMES_DIR/venv/bin/python"

# ---- 2. Personal Agent's own Hermes home + plugin --------------------------------------------------------------------
say "Installing the Personal Agent plugin"
mkdir -p "$RUNTIME"
rsync -a --delete --exclude '__pycache__' --exclude 'tests' "$REPO/plugin/" "$RUNTIME/plugin/"
rsync -a --delete --exclude '__pycache__' "$RUNTIME/plugin/personal_agent/" "$HERMES_HOME_DIR/plugins/personal_agent/"
if [ ! -f "$HERMES_HOME_DIR/config.yaml" ]; then
  # A first config: our plugin on, approvals asked through the app. The plugin's approval hook waits up to
  # 300 s for a person, so hook callbacks get longer than that. The model block is written by the setup
  # wizard (it never holds a key).
  cat > "$HERMES_HOME_DIR/config.yaml" <<'YAML'
plugins:
  enabled:
    - personal_agent
  hook_callback_timeout: 330
approvals:
  mode: manual
  timeout: 300
YAML
fi
if [ ! -f "$HERMES_HOME_DIR/SOUL.md" ]; then
  # A neutral starting persona; the setup wizard rewrites it with the name and personality you pick.
  (cd "$REPO/core" && "$PY" -c 'import sys, personas; personas.write_soul(sys.argv[1], "Personal Agent", "friendly")' \
    "$HERMES_HOME_DIR")
fi
chmod -R go-rwx "$HERMES_HOME_DIR"

# ---- 3. the core ---------------------------------------------------------------------------------------------------
say "Installing the core"
rsync -a --delete --exclude '__pycache__' --exclude 'tests' "$REPO/core/" "$RUNTIME/core/"
rsync -a --delete "$REPO/agents/" "$RUNTIME/agents/"
mkdir -p "$RUNTIME/voice"
rsync -a --delete --exclude '__pycache__' --exclude 'tests' "$REPO/voice/wake/" "$RUNTIME/voice/wake/"
mkdir -p "$PA_HOME/bin"
install -m 755 "$REPO/scripts/pa" "$PA_HOME/bin/pa"

cat > "$PA_HOME/install.json" <<JSON
{"repo": "$REPO", "hermes_tag": "$HERMES_TAG", "hermes_dir": "$HERMES_DIR", "hermes_home": "$HERMES_HOME_DIR",
 "hermes_python": "$PY", "core_python": "$PY", "runtime": "$RUNTIME"}
JSON

say "Registering the launch agent ($LABEL)"
mkdir -p "$LAUNCH_AGENTS" "$APP_SUPPORT/launch"
SHIM="$APP_SUPPORT/launch/pa-launch.sh"
"$PY" "$RUNTIME/core/render_launch_shim.py" "$SHIM" "$RUNTIME" "$PY" "$APP_SUPPORT" "$HERMES_HOME_DIR"
"$PY" "$RUNTIME/core/render_launch_agent.py" "$LAUNCH_AGENTS/$LABEL.plist" "$RUNTIME" "$PA_HOME" \
  "$HERMES_HOME_DIR" "$SHIM" "$APP_SUPPORT"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$LAUNCH_AGENTS/$LABEL.plist"

# ---- 4. optional local voice ----------------------------------------------------------------------------------------
# A reinstall rebuilds Hermes' venv, which drops the voice packages; voices already downloaded are kept, so put the
# packages back (this only downloads what is missing) rather than leave a voice that looks installed but cannot speak.
if [ "$WITH_VOICE" = 1 ] || ls "$APP_SUPPORT/voices/piper/"*.onnx >/dev/null 2>&1; then
  "$PA_HOME/bin/pa" voice install
else
  say "Voice: push-to-talk needs the local voice pack. Install it any time with: ~/.personal-agent/bin/pa voice install"
fi

# ---- 5. desktop app --------------------------------------------------------------------------------------------------
if [ "$BUILD_APP" = 1 ]; then
  say "Building the desktop app (a few minutes the first time)"
  (cd "$REPO/apps/desktop" && npm ci --no-audit --no-fund && npx tauri build --bundles app)
  app_src="$(ls -d "$REPO"/apps/desktop/src-tauri/target/release/bundle/macos/*.app | head -1)"
  [ -d "$app_src" ] || die "the desktop build did not produce an app bundle"
  mkdir -p "$HOME/Applications"
  rm -rf "$HOME/Applications/Personal Agent.app"
  cp -R "$app_src" "$HOME/Applications/Personal Agent.app"
  say "Opening Personal Agent"
  open "$HOME/Applications/Personal Agent.app"
else
  say "Core installed. Start it with: ~/.personal-agent/bin/pa start"
fi

say "Done. Add ~/.personal-agent/bin to your PATH to use the 'pa' command."
