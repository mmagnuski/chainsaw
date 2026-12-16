from numbers import Integral
from pathlib import Path
import yaml

import numpy as np
import pandas as pd

from psychopy import visual, core, event
from psychopy.clock import Clock
from psychopy.hardware.keyboard import KeyPress
from .response_box import RecoverableCedrusPad, ResponseBoxDisconnected


DEFAULT_CPOD_PULSE_MS = 30


# TODO - clean up and test LPT device mode
def set_up_triggers(send_triggers, device='lpt', xid_devices=None,
                    port_address=None, pulse_duration=None):
    '''Prepare procedure for sending triggers.

    Find Cedrus C-POD device and send a test trigger. Requires the pyxid2
    library to be installed and working.

    Parameters
    ----------
    send_triggers : bool
        Whether to send triggers. If ``False`` only function for logging
        triggers to a text file is returned. Otherwise, if ``True`` a function
        that sends triggers through c-pod (and also logs the triggers to a
        file) is returned.
    device : str
        The device to use to send triggers. Can be:
        * ``'lpt'`` - to use LPT port
        * ``'cpod'`` - to use Cedrus CPOD
    xid_devices : list
        Relevant for CPOD. If list of xid devices has been obtained earlier
        (when setting up response box for example) - it can be passed through
        this argument. This option is mostly useful for avoiding a rare bug
        when trying to obtain the list of xid devices two times results in an
        error the second time.
    port_address : str
        Relevant for LPT. String containing the address of the LPT port.

    Returns
    -------
    device : c-pod device object
        Cedrus c-pod device interface. If ``send_triggers`` is ``False`` then
        ``device`` is ``None``.
    trigger_fun : function
        Function used to send triggers. Uses experiment object and trigger
        value as inputs.
    '''
    if not send_triggers:
        return None, register_trigger

    if device == 'cpod':
        import pyxid2

        # szukamy c-pod'a w liście urządzeń xid
        if xid_devices is None:
            xid_devices = pyxid2.get_xid_devices()
        has_cedrus_cpod = ["Cedrus C-POD" in str(dev) for dev in xid_devices]

        if not any(has_cedrus_cpod):
            raise RuntimeError('Could not find the Cedrus c-pod device!')

        cpod_idx = np.where(has_cedrus_cpod)[0][0]
        device = xid_devices[cpod_idx]

        # we set pulse duration to be 30 ms by default
        pulse_duration = DEFAULT_CPOD_PULSE_MS if pulse_duration is None else pulse_duration
        device.set_pulse_duration(pulse_duration)
        device.activate_line(bitmask=255)
        return device, send_trigger_cpod
    elif device == 'lpt':
        if port_address is None:
            raise ValueError('You need to specify port_address to use LPT.')
        if isinstance(port_address, str):
            port_address = int(port_address, 0)

        try:
            # psychopy interface for LPT port
            from psychopy import parallel
            port = parallel.ParallelPort(address=port_address)

            # test port
            port.setData(4)
            core.wait(0.05)
            port.setData(0)
            return port, send_trigger_lpt
        except Exception:
            try:
                # older way using inpout32 dll (requires installation)
                from ctypes import windll
                windll.inpout32.Out32(port_address, 111)
                core.wait(0.1)
                windll.inpout32.Out32(port_address, 0)
                # Retain the address with the device for subsequent sends.
                return (windll.inpout32, port_address), send_trigger_lpt_inpout
            except Exception as exc:
                # add info about what was tried
                raise RuntimeError('Could not send triggers via LPT port.') from exc
    else:
        raise ValueError(f'Unknown trigger device: {device!r}')


# send trigger
def send_trigger_cpod(exp, code, clock=None):
    '''Send trigger via c-pod and register trigger time to log.'''
    exp.trigger_device.activate_line(bitmask=code)
    register_trigger(exp, code, clock=clock)


def send_trigger_lpt(exp, code, clock=None):
    '''Send a parallel-port trigger and log its time.'''
    exp.trigger_device.setData(code)
    register_trigger(exp, code, clock=clock)


def send_trigger_lpt_inpout(exp, code, clock=None):
    '''Send trigger via LPT port.

    Uses inpout32 library and registers trigger time to log.'''
    device, address = exp.trigger_device
    device.Out32(address, code)
    register_trigger(exp, code, clock=clock)


def register_trigger(exp, code, clock=None):
    '''Add trigger time and value to log.'''
    reset_clock(clock)
    time = exp.exp_clock.getTime()
    exp.trigger_log['trigger'].append(code)
    exp.trigger_log['time'].append(time)
    exp.trigger_log['trial'].append(exp.current_trial)


def reset_clock(clock):
    if clock is not None:
        if isinstance(clock, Clock):
            clock.reset()
        elif isinstance(clock, CedrusResponseBox):
            clock.device.reset_rt_timer()
        else:
            # Cedrus response box
            clock.reset_rt_timer()


def set_trigger(exp, event, clock=None):
    '''Prepare trigger to be sent to be activated during next window flip.'''
    if isinstance(event, Integral):
        exp.window.callOnFlip(exp.send_trigger, exp, event, clock=clock)
    elif event in exp.triggers:
        trig = exp.triggers[event]
        exp.window.callOnFlip(exp.send_trigger, exp, trig, clock=clock)
    else:
        raise KeyError(f'Unknown trigger: {event!r}')


# responses
# ---------
def set_up_response_box(match="Cedrus RB-", error=True, xid_devices=None,
                        recovery_settings=None, rb540_as_rb844=True):
    '''Set up the selected Cedrus pad. Disable rb540_as_rb844 for a real RB-540.'''
    if xid_devices is None:
        try:
            import pyxid2
        except (ImportError, OSError) as exc:
            if error:
                raise RuntimeError('Cedrus support requires pyxid2 and its FTDI driver.') from exc
            return None, None

        discovery_error = None
        for n in range(15):
            try:
                xid_devices = pyxid2.get_xid_devices()
                if xid_devices:
                    break
            except Exception as exc:
                discovery_error = exc
            core.wait(0.15)
        if xid_devices is None:
            if error:
                raise RuntimeError('Could not discover Cedrus devices.') from discovery_error
            return None, None
        if not xid_devices and not error:
            return None, None

    has_cedrus_response_box = [match in str(dev) for dev in xid_devices]
    if any(has_cedrus_response_box):
        device_idx = has_cedrus_response_box.index(True)
        response_box = xid_devices[device_idx]
        assert response_box.is_response_device()
        # A lab RB-844 sometimes reports RB-540. pyxid2 shares the RB-834
        # and RB-844 map. Replace only this device's in-memory mapping.
        if getattr(response_box, 'device_name', None) == 'Cedrus RB-540':
            from pyxid2.keymaps import rb_530_keymap, rb_834_keymap
            if rb540_as_rb844:
                response_box.keymap = rb_834_keymap.copy()
                print('Chainsaw: using the RB-844 layout for a pad reporting RB-540.')
            else:
                response_box.keymap = rb_530_keymap.copy()

        if recovery_settings is None:
            response_box.reset_base_timer()
            response_box.reset_rt_timer()
        else:
            response_box = RecoverableCedrusPad(response_box, recovery_settings)
            response_box.initialize_timers()
        return response_box, xid_devices
    else:
        if error:
            if len(xid_devices) == 0:
                raise RuntimeError('Could not find any Cedrus devices.')
            else:
                msg = ('Could not find any Cedrus device matching {} string.'
                       ' Found the following devices:')
                msg = msg.format(match)
                for dev in xid_devices:
                    msg += '\n* ' + str(dev)
                raise RuntimeError(msg)
        else:
            return None, xid_devices


def reformat_keys(keys, timeStamped, clock=None):
    if keys is None:
        return []
    if timeStamped:
        if len(keys) > 0:
            offset = 0
            if hasattr(timeStamped, 'getLastResetTime') and clock is not None:
                offset = clock.getLastResetTime() - timeStamped.getLastResetTime()
            keys = [(key.name, key.rt + offset) for key in keys]
    else:
        if len(keys) > 0:
            keys = [key.name for key in keys]
    return keys


def _uses_event_keyboard_backend(device):
    """Return whether a PsychoPy Keyboard uses the legacy event backend."""
    get_backend = getattr(device, 'getBackend', None)
    return callable(get_backend) and get_backend() == 'event'


# TODO: remove the inner Cedrus loop and use the Cedrus object .waitKeys
# TODO: do not use event.waitKeys
def waitKeys(device, keyList=None, timeStamped=False):
    '''Emulates event.waitKeys for Cedrus response box or keyboard.

    Gets only the first key that was pressed (not released).
    '''
    from psychopy.hardware.keyboard import Keyboard

    if device is None:
        keys = event.waitKeys(keyList=keyList, timeStamped=timeStamped)
    elif isinstance(device, Keyboard):
        if _uses_event_keyboard_backend(device):
            # PsychoPy 2026.2 passes a timestamped ``[name, time]`` pair to
            # KeyPress as its name in this backend. Key-list filtering then
            # rejects every response. Use the underlying event API directly.
            keys = event.waitKeys(keyList=keyList, timeStamped=timeStamped)
        else:
            keys = device.waitKeys(keyList=keyList, waitRelease=False)
            keys = reformat_keys(
                keys, timeStamped=timeStamped, clock=device.clock)
    elif isinstance(device, CedrusResponseBox):
        keys = reformat_keys(device.waitKeys(keyList=keyList), timeStamped)
    else: # assumes Cedrus response box
        if isinstance(device, CedrusResponseBox):
            device = device.device

        response_ok = False
        while not response_ok:
            while not device.has_response():
                device.poll_for_response()
            response = device.get_next_response()
            # response['key'], response['pressed'], response['time']
            key_ok = True if keyList is None else response['key'] in keyList
            response_ok = response['pressed'] and key_ok
        key, rt = response['key'], response['time'] / 1000
        if timeStamped:
            return (key, rt)
        else:
            return key
    if isinstance(keys, (list, tuple)) and len(keys) > 0:
        keys = keys[0]
    return keys


# TODO: remove the inner Cedrus loop and use the Cedrus object .getKeys
# TODO: do not use event.waitKeys
def getKeys(device, keyList=None, timeStamped=False, only_first=True):
    '''Emulates event.waitKeys for Cedrus response box or keyboard.

    Get all the pressed keys waiting in the buffer.
    '''
    from psychopy.hardware.keyboard import Keyboard

    if device is None:
        # assume default psychopy keyboard
        keys = event.getKeys(keyList=keyList, timeStamped=timeStamped)
    elif isinstance(device, Keyboard):
        if _uses_event_keyboard_backend(device):
            keys = event.getKeys(keyList=keyList, timeStamped=timeStamped)
        else:
            keys = device.getKeys(keyList=keyList, waitRelease=False)
            keys = reformat_keys(
                keys, timeStamped=timeStamped, clock=device.clock)

    elif isinstance(device, CedrusResponseBox):
        keys = reformat_keys(device.getKeys(keyList=keyList), timeStamped)

    else:
        if isinstance(device, CedrusResponseBox):
            device = device.device
        keys = list()
        device.poll_for_response()
        while len(device.response_queue):
            key_event = device.get_next_response()
            if key_event['pressed'] and (keyList is None
                                         or key_event['key'] in keyList):
                key, rt = key_event['key'], key_event['time'] / 1000
                if timeStamped:
                    keys.append((key, rt))
                else:
                    keys.append(key)
            device.poll_for_response()
        device.clear_response_queue()

    if len(keys) > 0 and only_first:
        keys = keys[0]
    return keys


# TODO - check / clean
def check_quit(exp, key=None):
    '''Check if quit key has been pressed.'''
    if exp.quitopt['enable']:
        def names(value):
            if value is None:
                return []
            if isinstance(value, tuple):
                return names(value[0]) if value else []
            if isinstance(value, list):
                return [name for item in value for name in names(item)]
            return [getattr(value, 'name', value)]

        pressed = names(key)
        if key is None or exp.response_device is not None:
            pressed.extend(names(event.getKeys(keyList=[exp.quitopt['button']])))
        if exp.quitopt['button'] in pressed or 'quit' in pressed:
            core.quit()


def get_device_clock(exp):
    from psychopy.hardware.keyboard import Keyboard

    # if Cedrus response box, then pass the response box to reset
    if exp.response_device is None:
        clock = exp.clock
    elif isinstance(exp.response_device, Keyboard):
        clock = exp.response_device.clock
    else:
        # Cedrus response box
        clock = exp.response_device
    return clock


# TODO: check if universal
def handle_responses(exp, correct_resp=None, key=None, rt=None, row=None,
                     send_trigger=True, prefix=None):
    '''Wait for the response given by subject and check its correctness.

    This function uses ``.current_idx`` attribute of the Experiment to locate
    the ``.beh`` dataframe row to which responses should be saved.

    The response trigger is sent before quit checks or behavioral processing.
    A captured quit key sends its configured trigger (default 0) and exits;
    otherwise, separate keyboard quit requests are polled after recording the
    response. Reaction times are the timestamps captured when reading the key.

    Parameters
    ----------
    exp : Experiment
        Experiment object - response keys, timings and experiment clock are
        taken from this object.
    correct_resp : str | list
        Correct response (or responses) for this question.
    rt : float | None
        Response time. If ``None``, then ``waitKeys`` is used to get reaction
        time.
    row : int | None
        Row index in ``.beh`` dataframe. If ``None``, then ``exp.current_idx``
        is used.
    send_trigger : bool
        Whether to send response trigger.
    prefix : str | None
        Prefix added to the column name. If ``None``, then no prefix is
        added.

    Returns
    -------
    resp : str
        Response key.
    ifcorrect : bool
        Whether the response is correct.
    RT : float
        Reaction time in seconds.
    '''
    if key is None and rt is None:
        key, rt = waitKeys(exp.response_device, keyList=exp.resp_keys,
                           timeStamped=get_device_clock(exp))

    # Keep hardware output first: no quit polling or dataframe access here.
    if send_trigger and key is not None:
        trigger = exp.triggers.get(key)
        if trigger is not None:
            exp.send_trigger(exp, trigger)

    # A captured quit is not a trial answer and need not have a correct_resp.
    # This check is after the trigger and does not poll for normal responses.
    if exp.quitopt['enable'] and key == exp.quitopt['button']:
        exp.check_quit(key=key)

    no_response = key is None
    if no_response and rt is None:
        rt = np.nan

    if no_response:
        response, ifcorrect = None, False
    else:
        # check if answer is correct:
        correct_resp = (correct_resp if correct_resp is not None
                        else exp.trials.iloc[exp.current_idx, :].correct_resp)
        response = exp.resp_mapping[key]
        if isinstance(correct_resp, str):
            ifcorrect = response == correct_resp if key is not None else False
        else:
            ifcorrect = response in correct_resp if key is not None else False

    prefix = '' if prefix is None else prefix
    row = exp.beh.index[exp.current_idx] if row is None else row
    exp.beh.loc[row, prefix + 'key'] = key
    exp.beh.loc[row, prefix + 'resp'] = response
    exp.beh.loc[row, prefix + 'ifcorrect'] = ifcorrect
    exp.beh.loc[row, prefix + 'RT'] = rt
    exp.check_quit(key=key)
    return key, ifcorrect, rt


def wait_on_screen(window, device, stimuli, key_list=None, clear=False, wait_keys=None):
    """Wait for navigation, redrawing this same page after pad recovery."""
    if wait_keys is None:
        wait_keys = waitKeys
    while True:
        for stimulus in stimuli:
            stimulus.draw()
        window.flip()
        try:
            if clear:
                clear_buffer(device)
            return wait_keys(device, keyList=key_list)
        except ResponseBoxDisconnected as error:
            error.pad.recover(window)


def clear_buffer(device=None):
    '''Clear buffer of the keyboard or the Cedurs response box.'''
    from psychopy.hardware.keyboard import Keyboard

    if device is None:
        event.getKeys()
    elif isinstance(device, Keyboard):
        device.clearEvents()
    elif isinstance(device, CedrusResponseBox):
        device.clear()  # only once?
    else:
        # taken from psychopy builder script:
        device.poll_for_response()
        while len(device.response_queue):
            device.clear_response_queue()
            device.poll_for_response()  # often there are more resps waiting!


# read settings
# -------------
def read_settings(config):
    '''Read experiment settings from .yaml file or python module.

    Parameters
    ----------
    config : str, module
        Name of the .yaml file or python module.

    Returns
    -------
    settings : dict
        Dictionary containing experiment settings.
    '''
    from types import ModuleType, FunctionType
    if isinstance(config, (str, Path)):
        # yaml file
        with open(config, 'r', encoding='utf-8') as f:
            settings = yaml.safe_load(f)
    elif isinstance(config, ModuleType):
        # python module
        settings = dict()
        attrs = [atr for atr in dir(config) if not atr.startswith('_')]
        for attr_name in attrs:
            value = getattr(config, attr_name)
            if not isinstance(value, (FunctionType, ModuleType)):
                settings[attr_name] = value
    else:
        raise TypeError('The `config` should be either a filename or'
                        ' python module, got {}.'.format(config))
    return settings


def apply_settings(exp, settings):
    '''Apply settings to the experiment object.'''
    exp.settings = settings
    exp.quitopt = exp.settings['quit']
    exp.send_triggers = exp.settings['send_triggers']
    exp.triggers = exp.settings['triggers'].copy()


# saving data
# -----------
def save_trigger_log(exp, postfix=''):
    '''Write trigger log to a .csv file.

    Triggers are saved to default data directory (``exp.data_dir``).'''
    if exp.last_log_save == len(exp.trigger_log['trigger']):
        return
    columns = ['time', 'trial', 'trigger']
    part_save = {key: exp.trigger_log[key][exp.last_log_save:] for key in columns}
    df = pd.DataFrame(part_save, columns=columns)
    fname = exp.session_files.path(postfix + '_trig.log')
    _append_csv(df, fname, index=False)
    exp.last_log_save = len(exp.trigger_log[columns[0]])


def save_beh_data(exp, postfix=''):
    '''Save current behavioral data to .csv file in data directory.'''
    completed = exp._completed_trial_indices
    save_beh = exp.beh.iloc[completed[exp.last_beh_save:], :]
    if save_beh.empty:
        return
    fname = exp.session_files.path(postfix + '.csv')
    _append_csv(save_beh, fname, index=True)
    exp.last_beh_save = len(completed)


def _append_csv(df, fname, index):
    needs_header = not fname.exists() or fname.stat().st_size == 0
    df.to_csv(fname, index=index, mode='a', header=needs_header)


# TODOs:
# - [ ] add docs
# - [ ] add waitKeys
# - [ ] add waitRelease=True
class CedrusResponseBox(object):
    def __init__(self, device):
        self.device = device
        if isinstance(device, RecoverableCedrusPad):
            self.pressed = device.held_keys
            self._pending = device.pending_keys
        else:
            self.pressed = {}
            self._pending = []

    def getKeys(self, keyList=None, waitRelease=False, clear=True):
        if waitRelease:
            raise NotImplementedError('waitRelease=True is not yet supported')
        return get_responses(self, keyList=keyList, clear=clear)

    def waitKeys(self, maxWait=float('inf'), keyList=None, waitRelease=False,
                 clear=True):
        if waitRelease:
            raise NotImplementedError('waitRelease=True is not yet supported')
        if clear:
            self.clear()
        timer = core.Clock()
        while timer.getTime() < maxWait:
            keys = self.getKeys(keyList=keyList, clear=clear)
            if keys:
                return keys
            core.wait(0.001)
        return None

    def clear(self):
        clear_buffer(device=self.device)
        self.pressed.clear()
        self._pending.clear()

    def clearEvents(self, eventType=None):
        self.clear()


# FIX: make two lists for pressed - in general and pressed_now
def get_responses(rbox, keyList=None, clear=True):

    device = rbox.device
    device.poll_for_response()
    while device.response_queue:
        response = device.get_next_response()
        name, rt = response['key'], response['time'] / 1000
        if response['pressed']:
            key = KeyPress(name, tDown=rt)
            key.name, key.rt, key.duration = name, rt, None
            rbox.pressed[name] = key
            rbox._pending.append(key)
        elif name in rbox.pressed:
            key = rbox.pressed.pop(name)
            key.duration = rt - key.rt
        device.poll_for_response()

    keys = [key for key in rbox._pending
            if keyList is None or key.name in keyList]
    if clear:
        rbox._pending[:] = [key for key in rbox._pending
                            if keyList is not None and key.name not in keyList]
    return keys


# TODO: integrate with show_break / present_break
def forced_break(window, device, time_min=180, skip_key='x'):

    def time_to_min_sec(time):
        minutes = int(np.floor(time / 60))
        seconds = int(time - minutes * 60)
        return minutes, seconds


    def time_to_text(time):
        minutes, seconds = time_to_min_sec(time)
        text = f'{minutes:02d}:{seconds:02d}'
        return text


    old_text = time_to_text(time_min)
    minutes, _ = time_to_min_sec(time_min)
    main_text = f'You have to take at least a {minutes}-minute break now.'
    txt = visual.TextStim(window, text=old_text, height=0.06, units='height')
    main_txt = visual.TextStim(window, text=main_text, height=0.05,
                               pos=(0, 0.25), units='height')

    pie = visual.Pie(window, radius=0.125, start=360, end=0, lineWidth=0.01,
                     lineColor='limegreen', interpolate=True,
                     fillColor='limegreen', units='height')


    clock = core.Clock()
    time = 0
    while time < time_min:
        # set timer text
        time_left = time_min - time
        new_text = time_to_text(time_left)

        if not new_text == old_text:
            txt.setText(new_text)
            old_text = new_text

        # set pie angle
        angle = 360 * (time / time_min)
        pie.setEnd(angle)

        # draw
        pie.draw()
        txt.draw()
        main_txt.draw()
        window.flip()

        # make sure it is possible to skip the break with keyboard
        keys = getKeys(None, only_first=False)
        if skip_key in keys:
            break

        # check time
        time = clock.getTime()

    main_txt.setText('You can proceed now, if you are ready.\nPress any key to'
                     ' do so.')
    wait_on_screen(window, device, [main_txt, txt])
