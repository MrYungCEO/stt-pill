# stt-pill

A tiny glassmorphism speech-to-text pill for Windows. Hit a hotkey (or click
the pill), talk, hit it again — the transcript appears in a glass bubble above
the pill and is auto-pasted into whatever text field you had focused.

Powered by [faster-whisper](https://github.com/SYSTRAN/faster-whisper) running
locally. No cloud, no telemetry.

![status](https://img.shields.io/badge/status-beta-red)
![python](https://img.shields.io/badge/python-3.9%2B-black)
![license](https://img.shields.io/badge/license-MIT-red)

## Features

- **Push-to-talk via global hotkey** — default `Ctrl+Shift+Space`.
- **Click-to-record** — ▶ start / ■ stop button on the pill itself.
- **Auto-paste into the active input** — your text field stays focused while
  the pill sits on top; pasting is via clipboard + `Ctrl+V`. The previous
  clipboard contents are restored.
- **Glass UI** — black + red palette, animated waveform while recording,
  orbital spinner while transcribing, transcript bubble that hovers above
  the pill, hover-only X close button.
- **Local transcription** — faster-whisper with int8 quantization runs fine
  on CPU; switch to CUDA + float16 if you have a GPU.
- **Drag-to-move** the pill anywhere on screen. Right-click to quit.

## Install

Requires Python 3.9+ on Windows. Linux/macOS may work but are untested.

```cmd
git clone https://github.com/MrYungCEO/stt-pill.git
cd stt-pill
python -m venv .venv
.venv\Scripts\activate
pip install -e .
```

Or the one-shot launcher (creates the venv on first run):

```cmd
run.bat
```

## Run

```cmd
stt-pill
```

…or, if you didn't `pip install`:

```cmd
python -m stt_pill.main
```

The first launch downloads the Whisper model into your Hugging Face cache
(~145 MB for `base`, ~75 MB for `tiny`, ~480 MB for `small`).

## Usage

1. Click into any text field (browser, Word, Discord, terminal — anything).
2. Press `Ctrl+Shift+Space` *or* click the green ▶ on the pill.
3. Speak. The pill turns red and shows a live waveform.
4. Press the hotkey again, or click the red ■.
5. The transcript fades in above the pill and is pasted into your text field.

## Configuration

All knobs live at the top of `src/stt_pill/main.py`:

| Setting              | Default                | What it does                                                |
| -------------------- | ---------------------- | ----------------------------------------------------------- |
| `HOTKEY`             | `"ctrl+shift+space"`   | Global toggle hotkey (any `keyboard`-library combo).        |
| `MODEL_SIZE`         | `"base"`               | `tiny`, `base`, `small`, `medium`, `large-v3`.              |
| `DEVICE`             | `"cpu"`                | `"cpu"` or `"cuda"`.                                        |
| `COMPUTE_TYPE`       | `"int8"`               | `int8` for CPU, `float16` for CUDA.                         |
| `LANGUAGE`           | `None`                 | `None` = auto-detect, or `"en"`, `"fr"`, …                  |
| `APPEND_SPACE`       | `True`                 | Add a trailing space after the pasted transcript.           |
| `BUBBLE_HOLD_MS`     | `3500`                 | How long the transcript bubble stays before fading.         |
| `PILL_BOTTOM_MARGIN` | `80`                   | Pixels above the bottom of the screen.                      |

## Troubleshooting

**The hotkey doesn't fire.** The `keyboard` library installs a low-level
keyboard hook. If your Python interpreter doesn't have permission, the hook
is silently ignored. Right-click `run.bat` → *Run as administrator* (or run
your terminal as admin and re-launch).

**Pasted text lands in the wrong place.** stt-pill snapshots the foreground
window at the moment recording starts and restores it before pressing
`Ctrl+V`. If you click into a different window mid-recording it will paste
into the *original* window. Stop and start again to retarget.

**`OSError: PortAudio library not found` on Windows.** Install the
`sounddevice` wheel directly: `pip install --upgrade sounddevice`. The wheel
ships PortAudio bundled.

**CUDA errors on `WhisperModel` init.** You need both CUDA and cuDNN on PATH
for the GPU build of CTranslate2. The CPU path (`DEVICE="cpu"`,
`COMPUTE_TYPE="int8"`) has zero extra system dependencies.

**Model takes forever to download.** Set `HF_HOME` to a fast disk before
launching, or pre-download with:

```cmd
python -c "from faster_whisper import WhisperModel; WhisperModel('base')"
```

## How it works

```
                 ┌──────────────────────────────────┐
   Hotkey ─────► │ on_toggle  →  GetForegroundWindow │
                 │            →  Recorder.start()    │
                 └──────────────────────────────────┘
                           │
              audio float32 @ 16 kHz, mono
                           │
                           ▼
                 ┌──────────────────────────────┐
                 │ WhisperModel.transcribe(VAD) │
                 └──────────────────────────────┘
                           │
                           ▼
       ┌──────────────────────────────────────────────┐
       │ TranscriptBubble.show()                      │
       │ pyperclip.copy(text)                         │
       │ SetForegroundWindow(saved_hwnd)              │
       │ keyboard.send("ctrl+v")                      │
       │ pyperclip.copy(previous_clipboard)           │
       └──────────────────────────────────────────────┘
```

The pill window has the `WS_EX_NOACTIVATE` style (via Qt's
`WindowDoesNotAcceptFocus` flag), so clicking it doesn't steal foreground —
your text field keeps its caret. The Win32 `SetForegroundWindow` call right
before `Ctrl+V` is a belt-and-suspenders safety net.

## Project layout

```
stt-pill/
├── LICENSE
├── README.md
├── CHANGELOG.md
├── pyproject.toml
├── requirements.txt
├── run.bat
└── src/
    └── stt_pill/
        ├── __init__.py
        └── main.py
```

## Contributing

Issues and PRs welcome. Keep the file count small — this is meant to stay a
single-file tool with no plugin system or config file.

## License

MIT — see [LICENSE](./LICENSE).
