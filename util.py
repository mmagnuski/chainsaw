import os
import time
import ntpath
import warnings


def file_path(fl):
    path = os.fspath(fl)
    return ntpath.dirname(path) if '\\' in path else os.path.dirname(path)


def get_subject_id():
    from psychopy import gui
    myDlg = gui.Dlg(title="Subject Info", size = (800,600))
    myDlg.addText('Participant ID')
    myDlg.addField('ID:')
    myDlg.show()  # show dialog and wait for OK or Cancel

    if myDlg.OK:  # Ok was pressed
        return myDlg.data['ID:'] if isinstance(myDlg.data, dict) else myDlg.data[0]
    else:
        return None


# triggers
# --------
def test_triggers(settings, signal=111):
    if not settings['send_triggers']:
        return False
    try:
        from ctypes import windll
        address = _port_address(settings)
        windll.inpout32.Out32(address, signal)
        time.sleep(0.1)
        windll.inpout32.Out32(address, 0)
        return True
    except Exception:
        warnings.warn('Could not send test trigger. :(')
        return False


def send_trigger(settings, code):
    if settings['send_triggers']:
        from ctypes import windll
        windll.inpout32.Out32(_port_address(settings), code)


def _port_address(settings):
    address = settings.get('port_address', settings.get('port_adress'))
    return int(address, 0) if isinstance(address, str) else address


# - [ ] turn this into a class where the fill_ratio (or other name) can be set
def progressbar(window, width=200, height=15, pos=(0, 0), perc=0.):
    # simple progressbar - add to chainsaw
    from psychopy import visual
    if not 0 <= perc <= 1:
        raise ValueError('perc must be between 0 and 1.')

    border = visual.Rect(window, width=width, height=height, pos=pos,
                         units='pix', lineWidth=2,
                         fillColor=[0, 0, 0], lineColor=[1, 1, 1])
    fill = visual.Rect(window, width=width * perc, height=height,
                       pos=(pos[0] - width / 2 + width * perc / 2, pos[1]),
                       units='pix', fillColor=[1, 1, 1])
    return border, fill
