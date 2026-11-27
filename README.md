<img src="soundboard_icon.png" width="96" align="right" alt="Soundboard icon">

# OBS Soundboard

A simple Windows soundboard with a dark theme and bright buttons, plus a row of
buttons that control media sources in OBS Studio.

## Features

- **45 sound buttons** (5 × 9) that play audio files from your drive: WAV, MP3, FLAC, OGG, AIFF.
- **Per-button audio output**: send each sound to a different device (speakers, headphones, a mixer channel).
- **Per-button volume** (0–200%) to even out loud and quiet files, with a Test button.
- **10 OBS media buttons** that play from start, play/pause, or stop a Media Source in OBS
  through the OBS WebSocket server.
- **Drag and drop** to rearrange buttons; each grid position keeps its color.
- **Instant triggering** on mouse-down (or on release, if you prefer), with an adjustable
  drag distance and an option to lock the layout.
- Resizable window; labels wrap to fit.
- Several sounds can play at once; **■ Stop sounds** or Esc stops them all.

## Requirements

- Windows 10 or 11
- Python 3.10 or newer (from [python.org](https://www.python.org/downloads/), with tkinter)
- OBS Studio 28+ for the OBS buttons (the WebSocket server is built in)

## Setup

```bash
pip install -r requirements.txt
```

Start the app:

```bash
pythonw soundboard.py
```

or double-click `Soundboard.bat`.

Optional: create Desktop and Start-menu shortcuts with the app's icon (they also make
the icon show correctly when the app is pinned to the taskbar):

```bash
python make_shortcuts.py
```

Run it again if you move the folder.

## Using it

| Action | How |
| --- | --- |
| Play a sound / trigger OBS media | Click the button |
| Choose file or OBS source, rename, output, volume, color | Right-click the button |
| Move a button | Ctrl+drag (or plain drag when buttons fire on release) |
| Stop all sounds | **■ Stop sounds** or Esc |
| Trigger mode, drag distance, lock layout | **⚙ Settings…** |
| OBS host, port, password | **OBS settings…** |

### Connecting to OBS

In OBS open **Tools → WebSocket Server Settings**, turn on **Enable WebSocket server**,
and note the port (default 4455) and password, if authentication is on. Enter them in
the soundboard's **OBS settings…**. Then right-click an OBS button and pick
**Choose OBS media source…**.

OBS plays the clip where the source sits in your scenes, so the source has to be in the
scene you're showing for viewers to see it.

## Your settings

Buttons and settings are saved to `soundboard.json` next to the script. It is in
`.gitignore` because it holds your file paths and OBS connection details.

## Icon

`soundboard.ico` is drawn by `make_icon.py`; edit the colors or layout there and run it
to regenerate the icon.

## License

[MIT](LICENSE)
