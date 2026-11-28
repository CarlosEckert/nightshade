# Nightshade

Dims your Windows screen below the hardware minimum and warms its colors, controlled by a slider in the system tray.

## Features

- **Brightness:** 100 % is your current hardware brightness, 0 % is nearly black.
- **Color temperature:** from standard colors (right) down to a warm, candle-like 2000 K (left), similar to Night Light.
- **Tray slider:** click or drag the sliders, or use the mouse wheel or arrow keys.
- **Ctrl+Esc** anywhere quits Nightshade instantly.
- **Nothing permanent:** no drivers, hardware settings or registry are changed. Screenshots and screen sharing stay undimmed.

## Requirements

- Windows 10 or 11
- Python 3.8+ with tkinter (included in the standard installer from [python.org](https://www.python.org/downloads/))
- `pystray` and `pillow` (see `requirements.txt`; installed automatically)

## Installation & autostart

1. Put `dimmer.py` and `install_autostart.bat` in the same folder.
2. **Double-click `install_autostart.bat`.** It installs the packages, adds Nightshade to Windows autostart (it starts at every sign-in, without a console window) and starts it right away.

Run it again to repair or remove autostart. If you move the folder, run it again.

To start Nightshade once without autostart, run `python dimmer.py`.

## Usage

- **Left-click** the tray icon to open the sliders. **Right-click** it for Reset and Exit.
- **Tip:** Windows hides new tray icons behind the **^** arrow next to the clock. Drag the Nightshade icon from there onto the taskbar so it's always one click away.

## Fail-safes

- 0 % is never completely black, and the dark layer never blocks mouse clicks or key presses.
- **Ctrl+Esc** removes the dimming instantly, even if the program hangs, and force-quits after 3 seconds if a clean exit fails.
- A watchdog removes all effects and quits if the program stops responding for 5 seconds.
- Any unexpected error removes all effects and exits.
- If Nightshade crashes or is killed, Windows removes both effects immediately. Nothing stays behind.
- The slider window always stays above the dark layer, and only one copy can run at a time.

## Settings

Settings are at the top of `dimmer.py`. For example, `MIN_LIGHT` sets how dark 0 % gets, `WARMEST_K` sets the warmest color, and `EXIT_ON_CTRL_ESC` turns the Ctrl+Esc shortcut on or off.

## Limitations

- The mouse cursor, Start menu and notification panels are not dimmed, because Windows always draws them on top.
- Color temperature is unavailable while Windows color filters or the Magnifier are in use.
- While Nightshade runs, Ctrl+Esc doesn't open the Start menu.

## Uninstall

Run `install_autostart.bat` and choose **[U]**, press **Ctrl+Esc**, then delete the folder.

