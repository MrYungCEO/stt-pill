# Changelog

All notable changes to this project will be documented in this file. The
format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-05-02

### Added
- Glassmorphism pill widget (frameless, translucent, always-on-top) anchored
  to the bottom-center of the primary screen.
- Global hotkey toggle (`Ctrl+Shift+Space` by default) to start / stop
  recording.
- On-pill ▶ start / ■ stop button with hover, press, halo, and pulse states.
- Hover-only X close affordance with smooth fade in/out.
- Audio waveform visualizer while recording; orbital spinner while
  transcribing.
- Glass transcript bubble that fades in above the pill with the final text,
  then auto-fades after 3.5 s.
- faster-whisper based transcription with VAD pre-filter; configurable model
  size, device, compute type, and language.
- Auto-paste of transcribed text into the previously focused input via
  clipboard + `Ctrl+V`, with Win32 foreground-window snapshot/restore so the
  pill never steals focus.
- Drag-to-move the pill on the body; right-click to quit.
- Black + red palette throughout.
