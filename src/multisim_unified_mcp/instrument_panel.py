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

def decline_convergence(pid, title):
    """Decline only the owned simulator's explicit invitation to change solver settings."""
    import win32gui as gui
    import win32process
    if title not in ('仿真错误', 'Simulation Error'):
        return False
    matches = []
    def inspect(window, _):
        if (win32process.GetWindowThreadProcessId(window)[1] == pid and gui.IsWindowVisible(window)
                and gui.GetWindowText(window) == title and gui.GetClassName(window)=='#32770'):
            no = gui.GetDlgItem(window, 7)
            if (no and gui.GetClassName(no)=='Button' and gui.IsWindowEnabled(no)
                    and gui.GetDlgItem(window,6)):
                matches.append(no)
        return True
    gui.EnumWindows(inspect,None)
    if len(matches)!=1 or not any(re.search('收敛助手|convergence assistant',t,re.I)
                                 for t in dialog_text(pid,title)):
        return False
    gui.PostMessage(matches[0],0xF5,0,0)  # BM_CLICK, IDNO only
    return True


def place_instrument(host, kind, x, y):
    """Run a discovered NI command on the private document, then snap the symbol to the grid."""
    import win32gui as gui
    import win32process
    from time import sleep, monotonic
    from .wiring import terminal_groups, inside, overlaps
    if not host.owned or not host.agent:
        raise ValueError('Open a private working copy before placing instruments')
    if host.interactive_status()['state_name'] not in ('stopped','unprepared'):
        raise ValueError('Stop F5 first')
    hwnd = int(host.agent.exports_sync.identity()['hwnd'],16)
    if win32process.GetWindowThreadProcessId(hwnd)[1]!=host.process.pid:
        raise RuntimeError('Editor identity changed')
    projects = host.call('projects')['projects']
    if len(projects)!=1 or not projects[0]['selected']:
        raise ValueError('Instrument placement needs a single working document')
    bars = []
    def find_toolbar(w,_):
        if gui.GetDlgCtrlID(w)==59468 and gui.GetClassName(w).startswith('BCGToolBar:'):
            bars.append(w)
        return True
    gui.EnumChildWindows(hwnd,find_toolbar,None)
    bar = bars[0] if len(bars)==1 else None
    if not bar or not gui.GetClassName(bar).startswith('BCGToolBar:'):
        raise RuntimeError('Multisim Instruments toolbar unavailable')
    ids = [n for label,n in host.call('instrumentCommands',dict(bar=bar))['result']
           if label==kind and 0<n<65535]
    if len(ids)!=1:
        raise ValueError(f'{kind} command unavailable or ambiguous on this installation')
    mdi = gui.FindWindowEx(hwnd,0,'MDIClient',None)
    child = gui.SendMessage(mdi,0x229,0,0)
    view = gui.GetDlgItem(child,59648)
    if not view or not gui.GetClassName(view).startswith('AfxFrameOrView'):
        raise RuntimeError('Expected an active schematic view')
    before = host.call('layoutState')
    old = {c['id'] for c in before['components']}
    bounds = before['page']['bounds']
    if not (bounds['left']<x<bounds['right'] and bounds['top']<y<bounds['bottom']):
        raise ValueError('Place the instrument center inside the sheet')
    checkpoint = host.checkpoint()
    try:
        gui.PostMessage(hwnd,0x111,ids[0],0)
        sleep(.8)
        if gui.SendMessage(mdi,0x229,0,0)!=child:
            raise RuntimeError('Active sheet changed')
        _,_,width,height = gui.GetClientRect(view)
        pos = min(300,width//2) | (min(230,height//2)<<16)
        for msg in (512,513,514):
            gui.PostMessage(view,msg,int(msg==513),pos)
        end = monotonic()+5
        while True:
            sleep(.2)
            added = [p for p in host.call('layoutState')['components'] if p['id'] not in old]
            if added or monotonic()>end:
                break
        gui.PostMessage(view,256,27,0)
        if len(added)!=1 or not added[0]['ref'].startswith(kind):
            raise RuntimeError('No unique instrument returned after placement')
        part = added[0]
        box = part['body_bounds']
        dx = 9*round((x-(box['left']+box['right'])/2)/9)
        dy = 9*round((y-(box['top']+box['bottom'])/2)/9)
        if dx or dy:
            host.call('move',dict(ref=part['id'],dx=dx,dy=dy))
        after = host.call('layoutState')
        item, = [c for c in after['components'] if c['id']==part['id']]
        if (not inside(item['bounds'],bounds) or any(overlaps(item['bounds'],p['bounds'])
                for p in before['components']) or terminal_groups(before['wires'])!=terminal_groups(after['wires'])
                or len(after['wires'])!=len(before['wires']) or len(after['components'])!=len(old)+1):
            raise RuntimeError('Instrument overlaps existing artwork or changes wiring')
        host.call('markModified')
    except Exception:
        if gui.IsWindow(view):
            gui.PostMessage(view,256,27,0)
        host.restore(checkpoint)
        raise
    host.undo_stack.append(checkpoint)
    host.redo_stack.clear()
    host.topology_dirty = True
    return dict(ref=item['ref'],pins=item['pins'],bounds=item['bounds'],undo_depth=len(host.undo_stack))


SWITCH_DIALOG = ('交互式数字常数','Interactive Digital Constant','INTERACTIVE_DIGITAL_CONSTANT')


def assign_switch_key(host,ref,key):
    """Only immediately after placing a single selected stock switch on a managed sheet."""
    import win32gui as gui
    import win32process
    from time import monotonic,sleep
    hwnd = int(host.agent.exports_sync.identity()['hwnd'],16)
    pid = host.process.pid
    if not host.owned or win32process.GetWindowThreadProcessId(hwnd)[1]!=pid:
        raise RuntimeError('Expected a private editor')
    # Edit > Properties on the pinned 14.3 build.
    gui.PostMessage(hwnd,273,40116,0)
    matches = []
    def find(w,_):
        if (win32process.GetWindowThreadProcessId(w)[1]==pid and gui.GetClassName(w)=='#32770'
                and gui.GetWindowText(w) in SWITCH_DIALOG):
            matches.append(w)
        return True
    deadline = monotonic()+6
    while not matches and monotonic()<deadline:
        sleep(.1)
        gui.EnumWindows(find,None)
    if len(matches)!=1:
        raise RuntimeError('Expected newly placed switch properties')
    dialog, = matches
    try:
        controls = []
        def collect(c,_):
            if gui.GetDlgCtrlID(c)==10542 and gui.GetClassName(c)=='ComboBox':
                controls.append(c)
            return True
        sleep(.2)
        gui.EnumChildWindows(dialog,collect,None)
        box, = controls
        ex = gui.GetParent(box)
        page = gui.GetParent(ex)
        import ctypes
        index = ' ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'.index(key)
        if gui.SendMessage(box,326,0,0)!=37 or gui.SendMessage(box,329,index,0)!=1:
            raise RuntimeError('Unexpected switch key list')
        label = ctypes.create_unicode_buffer(8)
        ctypes.windll.user32.SendMessageW(box,328,index,label)
        if label.value!=key or gui.SendMessage(box,334,index,0)!=index:
            raise RuntimeError(f'Key {key} unavailable')
        gui.SendMessage(page,273,10542+65536,ex)
        gui.PostMessage(gui.GetDlgItem(dialog,1),245,0,0)
        deadline = monotonic()+4
        while gui.IsWindow(dialog) and monotonic()<deadline:
            sleep(.08)
        if gui.IsWindow(dialog):
            raise RuntimeError('Could not confirm switch key')
    finally:
        if gui.IsWindow(dialog):
            gui.PostMessage(dialog,16,0,0)
    item, = [p for p in host.call('layoutState')['components'] if p['ref']==ref]
    if not any(v['kind']=='value' and v['text'].split('=')[-1].strip()==key for v in item['labels']):
        raise RuntimeError(f'Cannot verify key {key} on {ref}')
