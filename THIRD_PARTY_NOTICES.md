# Third-party notices

Personal Agent is licensed under Apache-2.0 (see `LICENSE`). It builds on the open-source projects
below. Licenses were checked against each project's own metadata (PyPI, the repository's license file, the
voice model cards) when v0.1 was prepared. Nothing in this table is vendored into the repository unless the "How it is used" column says
so: most pieces are installed by `install.sh` or downloaded on demand into your own machine.

| Project | License | How it is used |
|---|---|---|
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) (Nous Research) | MIT | The agent runtime. Installed unmodified at a pinned release (`v2026.9.24`) into `~/.personal-agent/hermes`. Not vendored. |
| [whisper.cpp](https://github.com/ggml-org/whisper.cpp) | MIT | Local speech to text (`whisper-server`). Installed with Homebrew by `pa voice install`. |
| Whisper model weights (OpenAI), ggml conversions | MIT | Downloaded on demand into `~/Library/Application Support/PersonalAgent/voices/whisper`. |
| [Piper](https://github.com/OHF-Voice/piper1-gpl) (`piper-tts`) | GPL-3.0-or-later (current releases; older releases were MIT) | Local text to speech. Installed on demand into your Hermes environment by `pa voice install`; never bundled or linked into this repository's code, which calls it as an optional runtime dependency. |
| Piper voices ([rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices)) | Per voice: see each voice's `MODEL_CARD` | Downloaded on demand. The default voice, `en_US-libritts_r-medium`, is trained on LibriTTS-R (CC BY 4.0) and, per its model card, fine-tuned from the `lessac` voice, whose Blizzard 2013 dataset has its own license terms. Other voices carry their own dataset licenses, some for non-commercial use only: read each voice's model card before commercial use. No voice is redistributed by this project. |
| [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) and the `kokoro` package | Apache-2.0 | Optional higher-quality local voice. Not installed by default. It pulls in PyTorch (BSD-3-Clause) and uses espeak-ng (GPL-3.0) as an external program. |
| [Tauri](https://tauri.app) and its plugins | MIT or Apache-2.0 | The desktop app shell. Installed by Cargo when the app is built. |
| [React](https://react.dev) | MIT | Desktop app UI. Installed by npm. |
| [Vite](https://vitejs.dev) | MIT | Desktop app build tool. Installed by npm. |
| [websockets](https://github.com/python-websockets/websockets) | BSD-3-Clause | The core's WebSocket server and the plugin's gate client. |
| [PyYAML](https://pyyaml.org) | MIT | Reading and writing Hermes' `config.yaml`. |
| [httpx](https://www.python-httpx.org) | BSD-3-Clause | HTTP client in the core. |
| [PyJWT](https://github.com/jpadilla/pyjwt) and [cryptography](https://cryptography.io) | MIT; Apache-2.0 or BSD-3-Clause | Signing Apple push tokens, only if you add your own APNs key. |
| [psutil](https://github.com/giampaolo/psutil) | BSD-3-Clause | Process and resource checks. |
| [keyring](https://github.com/jaraco/keyring) | MIT | OS keychain access on Windows and Linux. |
| [huggingface_hub](https://github.com/huggingface/huggingface_hub) | Apache-2.0 | Downloading voices on demand. |
| [cua-driver](https://github.com/trycua/cua) | MIT | Optional computer-use helper that Hermes drives. Installed only when you run `pa computer-use install`. |
| [Pillow](https://python-pillow.org) and [NumPy](https://numpy.org) | MIT-CMU (HPND); BSD-3-Clause | Development only: `scripts/make_icons.py` renders the app icon. |

The app icon (`assets/icon/`) was drawn for this project and is covered by this repository's license.

## Hermes Agent license

```
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
