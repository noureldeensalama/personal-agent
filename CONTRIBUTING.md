# Contributing

Thanks for looking. This is a personal project at v0.1, so issues and small pull requests are the
easiest to take in.

## Set up

```bash
./install.sh --no-app                 # core + Hermes + plugin, no desktop build
cd apps/desktop && npm install && npm run tauri dev    # the desktop app against your core
```

Run the tests before you open a pull request:

```bash
python -m pytest -q core/tests
python -m pytest -q plugin/tests
python evals/run_evals.py
cd apps/desktop && npm test
```

## Rules the code keeps

- **Nothing leaves the machine without the gate.** A new tool that sends, posts, submits, pays or
  deletes must call `personal_agent.gate.request_approval` (or be listed in
  `approval_hook.RISKY`) and must do nothing when the answer is not an explicit yes. Add an eval case
  for it in `evals/cases.json`.
- **No secrets in files.** Keys and passwords go through `core/keys.py` into the OS keychain. Never
  log them, never write them to config, never put real ones in tests.
- **No network in tests.** Tests and evals use fakes for models, SMTP, the clipboard and the browser.
  Fixtures use invented people and `example.com` addresses.
- **Plain words in the interface.** Errors say what went wrong and what to do next.
- **Colours come from tokens.** Desktop: `apps/desktop/src/tokens.css`. iOS: `Theme.swift`. Check new
  text and control colours against WCAG AA in both themes.
- **Hermes is used through its public plugin API and gateway contract only.** No patches to Hermes.

## Commits

Small and focused, in the form `feat: …`, `fix: …`, `docs: …`, `chore: …`.
