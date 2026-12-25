---
status: testing
phase: 21-sessioncontroller-hardened-local-web-ui
source: [21-VERIFICATION.md]
started: "2026-12-25T15:25:00Z"
updated: "2026-12-25T15:25:00Z"
---

## Current Test

number: 1
name: Windows Chrome --app= handoff lifecycle while Chrome is already running
expected: |
  Starting `python main.py` while an existing Chrome window is open launches the `--app=` window, keeps the server alive even if the launcher child exits 0, and clicking Quit shuts down cleanly with zero lingering `python.exe`.
awaiting: user response

## Tests

### 1. Windows Chrome --app= handoff lifecycle while Chrome is already running
expected: Starting `python main.py` while an existing Chrome window is open launches the `--app=` window, keeps the server alive even if the launcher child exits 0, and clicking Quit shuts down cleanly with zero lingering `python.exe`.
result: [pending]

### 2. Interactive operator visual spot-check of Light Hybrid & VS Code Dark Modern themes
expected: Both themes match the approved mockups with readable contrast, unclipped Request Inspector rows, working Sun/Moon toggle, and full unredacted Authorization/Set-Cookie values (zero dot-masking).
result: [pending]

## Summary

total: 2
passed: 0
issues: 0
pending: 2
skipped: 0
blocked: 0

## Gaps
