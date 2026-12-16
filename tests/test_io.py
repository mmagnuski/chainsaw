import ctypes
import sys
from types import SimpleNamespace

import pandas as pd
import pytest
import yaml

from chainsaw import io_utils as io
from psychopy import event


def response(key=1, pressed=True, time=100):
    return {'key': key, 'pressed': pressed, 'time': time}


def test_safe_yaml_reader(tmp_path):
    path = tmp_path / 'settings.yaml'
    path.write_text('times: {fix: 0.1}\n')
    assert io.read_settings(path) == {'times': {'fix': 0.1}}
    path.write_text('!!python/tuple [1, 2]')
    with pytest.raises(yaml.constructor.ConstructorError):
        io.read_settings(path)


def test_lpt_setup_and_sender(exp, monkeypatch):
    values = []
    port = SimpleNamespace(setData=values.append)
    def parallel_port(address):
        assert address == 0x378
        return port
    monkeypatch.setitem(sys.modules, 'psychopy.parallel',
                        SimpleNamespace(ParallelPort=parallel_port))
    exp.settings.update(send_triggers=True, port_address='0x0378')
    exp.send_triggers = True
    exp.set_triggers()
    exp.send_trigger(exp, 17)
    assert values == [4, 0, 17]
    assert exp.trigger_log['trigger'] == [17]


def test_disabled_trigger_setup_selects_logging_only(exp):
    exp.trigger_device, exp.send_trigger = io.set_up_triggers(False)
    exp.send_trigger(exp, 18)
    assert exp.trigger_device is None
    assert exp.trigger_log['trigger'] == [18]


def test_inpout_fallback(exp, monkeypatch):
    def fail(**kwargs):
        raise OSError('No parallel driver')
    monkeypatch.setitem(sys.modules, 'psychopy.parallel', SimpleNamespace(ParallelPort=fail))
    sent = []
    dll = SimpleNamespace(Out32=lambda address, code: sent.append((address, code)))
    monkeypatch.setattr(ctypes, 'windll', SimpleNamespace(inpout32=dll), raising=False)
    exp.trigger_device, exp.send_trigger = io.set_up_triggers(True, port_address='0x378')
    exp.send_triggers = True
    exp.send_trigger(exp, 9)
    assert sent == [(0x378, 111), (0x378, 0), (0x378, 9)]
    assert exp.trigger_log['trigger'] == [9]


def test_discovery_failure_and_explicit_device_list(devices, monkeypatch):
    def fail():
        raise OSError('USB unavailable')
    monkeypatch.setitem(sys.modules, 'pyxid2', SimpleNamespace(get_xid_devices=fail))
    assert io.set_up_response_box(error=False) == (None, None)
    with pytest.raises(RuntimeError, match='discover'):
        io.set_up_response_box(error=True)
    box = devices.Cedrus()
    assert io.set_up_response_box(xid_devices=[box])[0] is box
    cpod = SimpleNamespace()
    assert io.set_up_response_box(xid_devices=[cpod], error=False) == (None, [cpod])


def test_missing_cedrus_dependency_respects_error(monkeypatch):
    monkeypatch.setitem(sys.modules, 'pyxid2', None)
    with pytest.raises(RuntimeError, match='pyxid2'):
        io.set_up_response_box(error=True)
    assert io.set_up_response_box(error=False) == (None, None)


def test_missing_ftdi_driver_allows_optional_keyboard_fallback(monkeypatch):
    import builtins
    original_import = builtins.__import__
    def import_without_driver(name, *args, **kwargs):
        if name == 'pyxid2':
            raise OSError('libftd2xx.so: cannot open shared object file')
        return original_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', import_without_driver)
    assert io.set_up_response_box(error=False) == (None, None)
    with pytest.raises(RuntimeError, match='FTDI driver'):
        io.set_up_response_box(error=True)


@pytest.mark.parametrize('key', ['q', ('q', 0.2), [('q', 0.2)], ['q']])
def test_quit_recognizes_captured_key_formats(exp, key, devices):
    exp.response_device = devices.Keyboard()
    with pytest.raises(SystemExit):
        io.check_quit(exp, key=key)


@pytest.mark.parametrize('trigger', [0, 243])
@pytest.mark.parametrize('send_trigger', [True, False])
def test_response_handler_sends_quit_trigger_then_exits(exp, monkeypatch,
                                                       trigger, send_trigger):
    exp.settings['triggers']['q'] = trigger
    exp.set_responses(xid_devices=[])
    exp.beh = pd.DataFrame({'trial': [1]})
    exp.current_idx = 0
    expected = [trigger] if send_trigger else []
    original_check_quit = exp.check_quit
    def quit_after_trigger(key=None):
        assert exp.trigger_log['trigger'] == expected
        original_check_quit(key=key)
    monkeypatch.setattr(exp, 'check_quit', quit_after_trigger)
    with pytest.raises(SystemExit):
        io.handle_responses(exp, key='q', rt=0.2, send_trigger=send_trigger)
    assert exp.trigger_log['trigger'] == expected
    assert 'resp' not in exp.beh.columns


@pytest.mark.parametrize('device_kind', ['keyboard', 'cedrus'])
@pytest.mark.parametrize('backend', ['lpt', 'cpod'])
@pytest.mark.parametrize('request_quit', [False, True])
def test_response_trigger_and_recording_precede_quit_poll(
        exp, monkeypatch, devices, device_kind, backend, request_quit):
    if device_kind == 'cedrus':
        exp.set_responses(xid_devices=[devices.Cedrus()])
    else:
        exp.response_device = devices.Keyboard()
    key = exp.resp_inv_mapping['yes']
    exp.trials = pd.DataFrame({'trial': [1], 'correct_resp': ['yes']})
    exp.reset_beh()
    exp.current_idx = 0
    operations = []
    def emit(code):
        # Neither quit checking nor behavioral processing should delay output.
        assert 'resp' not in exp.beh.columns
        operations.append(('trigger', code))
    exp.trigger_device = SimpleNamespace(setData=emit, activate_line=lambda bitmask: emit(bitmask))
    exp.send_trigger = io.send_trigger_lpt if backend == 'lpt' else io.send_trigger_cpod
    exp.send_triggers = True
    def poll_quit(keyList):
        assert operations == [('trigger', 21)]
        assert exp.beh.loc[0, 'resp'] == 'yes'
        assert exp.beh.loc[0, 'RT'] == 0.25
        assert exp.beh.loc[0, 'ifcorrect'] == True
        operations.append(('quit_poll', keyList))
        devices.Clock.now += 10  # simulated slow polling cannot shift the trigger
        return ['q'] if request_quit else []
    monkeypatch.setattr(event, 'getKeys', poll_quit)
    if request_quit:
        with pytest.raises(SystemExit):
            io.handle_responses(exp, key=key, rt=0.25)
    else:
        assert io.handle_responses(exp, key=key, rt=0.25) == (key, True, 0.25)
    assert operations == [('trigger', 21), ('quit_poll', ['q'])]
    assert exp.trigger_log['time'] == [0]
    assert exp.beh.loc[0, 'RT'] == 0.25


def test_response_handler_records_valid_and_missing_answers(exp):
    exp.trials = pd.DataFrame({'trial': [1, 2], 'correct_resp': ['yes', 'no']},
                              index=[10, 20])
    exp.reset_beh()
    exp.current_idx = 0
    assert io.handle_responses(exp, key='f', rt=0.25) == ('f', True, 0.25)
    assert exp.beh.loc[10, 'resp'] == 'yes'
    assert exp.beh.loc[10, 'RT'] == 0.25
    exp.current_idx = 1
    key, correct, rt = io.handle_responses(exp, key=None, rt=float('nan'))
    assert key is None and correct is False and pd.isna(rt)
    assert exp.beh.loc[20, 'ifcorrect'] == False
    assert exp.trigger_log['trigger'] == [21]


def test_scalar_cedrus_key_does_not_break_quit_check(exp, devices):
    exp.response_device = devices.Cedrus()
    io.check_quit(exp, key=1)


def test_clear_keyboard_removes_unreleased_keys(devices):
    keyboard = devices.Keyboard()
    keyboard.keys = [devices.KeyPress('f', 0.1)]
    io.clear_buffer(keyboard)
    assert keyboard.cleared
    assert keyboard.getKeys(waitRelease=False) == []


def test_keyboard_timestamps_use_requested_clock(devices):
    requested = devices.Clock()
    devices.Clock.now = 5
    keyboard = devices.Keyboard()
    keyboard.keys = [devices.KeyPress('f', 0.25)]
    assert io.getKeys(keyboard, timeStamped=requested) == ('f', 5.25)
    keyboard.keys = [devices.KeyPress('f', 0.25)]
    assert io.waitKeys(keyboard, timeStamped=requested) == ('f', 5.25)


def test_event_keyboard_backend_bypasses_broken_hardware_api(
        devices, monkeypatch):
    keyboard = devices.Keyboard(backend='event')

    def should_not_be_called(**kwargs):
        raise AssertionError('PsychoPy Keyboard event backend was called')

    keyboard.getKeys = should_not_be_called
    keyboard.waitKeys = should_not_be_called
    monkeypatch.setattr(
        event, 'getKeys',
        lambda keyList, timeStamped: [('f', 0.25)] if timeStamped else ['f'])
    monkeypatch.setattr(
        event, 'waitKeys',
        lambda keyList, timeStamped: [('j', 0.5)] if timeStamped else ['j'])

    assert io.getKeys(keyboard, keyList=['f']) == 'f'
    assert io.getKeys(
        keyboard, keyList=['f'], timeStamped=True) == ('f', 0.25)
    assert io.waitKeys(keyboard, keyList=['j']) == 'j'
    assert io.waitKeys(
        keyboard, keyList=['j'], timeStamped=True) == ('j', 0.5)


def test_cedrus_release_updates_duration_without_new_response(devices):
    device = devices.Cedrus([response()])
    box = io.CedrusResponseBox(device)
    keys = box.getKeys()
    assert len(keys) == 1
    assert keys[0].duration is None
    device.response_queue.append(response(pressed=False, time=350))
    assert box.getKeys() == []
    assert keys[0].duration == pytest.approx(0.25)


def test_cedrus_peek_filter_and_wait(devices):
    device = devices.Cedrus([response(), response(key=2, time=200)])
    box = io.CedrusResponseBox(device)
    peek = box.getKeys(keyList=[1], clear=False)
    assert box.getKeys(keyList=[1], clear=False)[0] is peek[0]
    assert box.getKeys(keyList=[1])[0] is peek[0]
    assert box.getKeys(keyList=[1]) == []
    assert box.waitKeys(keyList=[2], clear=False)[0].name == 2
    box.clearEvents()
    assert box.waitKeys(maxWait=0.003) is None
