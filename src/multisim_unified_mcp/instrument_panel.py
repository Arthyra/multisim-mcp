"""Controls exposed by an open Multisim Speaker panel. Never click by coordinates."""
import re
from math import isfinite


def dialog_text(pid, title):
    # Do not read edit fields, file choosers or unrelated processes.
    if not re.search(r'simulation error|convergence assistant|仿真错误|收敛助手', title, re.I):
        return []
    import win32gui as gui
    import win32process
    messages = []

    def collect(hwnd, _):
        if (win32process.GetWindowThreadProcessId(hwnd)[1] == pid
                and gui.IsWindowVisible(hwnd) and gui.GetWindowText(hwnd) == title):
            def label(child, unused):
                if gui.GetClassName(child) == 'Static' and gui.IsWindowVisible(child):
                    text = gui.GetWindowText(child)
                    if text:
                        messages.append(text[:500])
                return True
            gui.EnumChildWindows(hwnd, label, None)
        return True

    gui.EnumWindows(collect, None)
    return messages[:12]


def speaker(pid, ref, play=False, duration_s=None, sample_rate=None):
    import win32gui as gui
    import win32process
    import win32con
    if not re.fullmatch(r'XLV[0-9]+', ref):
        raise ValueError('Expected a Speaker instrument reference such as XLV1')
    if duration_s is not None and (not isfinite(duration_s) or not .01 <= duration_s <= 30):
        raise ValueError('Playback duration must be between 0.01 and 30 s')
    if sample_rate is not None and not 8000 <= sample_rate <= 96000:
        raise ValueError('Use 8000..96000 samples/s')
    if play and (duration_s is not None or sample_rate is not None):
        raise ValueError('Configure before collecting samples, then request playback separately')
    matches = []

    def find(hwnd, _):
        if (win32process.GetWindowThreadProcessId(hwnd)[1] == pid and gui.IsWindowVisible(hwnd)
                and gui.GetWindowText(hwnd).strip() == 'Speaker-' + ref):
            matches.append(hwnd)
        return True

    gui.EnumWindows(find, None)
    if len(matches) != 1:
        raise ValueError(f'Open exactly one Speaker-{ref} panel in this Multisim session')
    panel, = matches
    controls = []

    def read(hwnd, _):
        if gui.IsWindowVisible(hwnd):
            controls.append((hwnd, gui.GetClassName(hwnd), gui.GetWindowText(hwnd).replace('&', '').strip()))
        return True

    gui.EnumChildWindows(panel, read, None)
    buttons = [h for h, kind, text in controls if kind == 'Button' and text in ('Play Sound', '播放声音')]
    editable = {}
    for label, key in [('Playback Duration (s)', 'duration_s'), ('Sample Rate (Hz)', 'sample_rate')]:
        labels = [h for h, kind, text in controls if kind == 'Static' and text == label]
        if len(labels) != 1:
            continue
        x, _, _, bottom = gui.GetWindowRect(labels[0])
        fields = [h for h, kind, _ in controls if kind == 'Edit'
                  and 0 <= gui.GetWindowRect(h)[1]-bottom <= 12 and abs(gui.GetWindowRect(h)[0]-x) <= 12]
        if len(fields) == 1:
            editable[key] = fields[0]
    ready = len(buttons) == 1 and bool(gui.IsWindowEnabled(panel) and gui.IsWindowEnabled(buttons[0]))
    changes = {k: v for k, v in dict(duration_s=duration_s, sample_rate=sample_rate).items() if v is not None}
    for k in changes:
        if k not in editable or not gui.IsWindowEnabled(editable[k]) or not gui.IsWindowEnabled(panel):
            raise RuntimeError('Cannot identify an enabled native edit field: ' + k)
    if changes and len(set(editable.values())) != len(editable):
        raise RuntimeError('Ambiguous Speaker controls')
    for k, value in changes.items():
        import ctypes
        data = ctypes.create_unicode_buffer(str(value))
        gui.SendMessageTimeout(editable[k], win32con.WM_SETTEXT, 0, ctypes.addressof(data),
                               win32con.SMTO_ABORTIFHUNG, 1000)
    if play:
        if not ready:
            raise RuntimeError('Play Sound unavailable. Stop F5 after collecting the selected duration. Custom panels may not expose a native button.')
        gui.SendMessageTimeout(buttons[0], win32con.BM_CLICK, 0, 0, win32con.SMTO_ABORTIFHUNG, 2000)
    return dict(ref=ref, panel_open=True, panel_class=gui.GetClassName(panel), play_control_found=len(buttons)==1, play_enabled=ready,
                editable_fields=list(editable), requested_fields=changes, playback_requested=play,
                audio_output_verified=False)
