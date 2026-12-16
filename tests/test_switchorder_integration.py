"""Run the sibling experiment's real procedure with simulated display/hardware.

Requires openpyxl and an exp_switchorder checkout beside chainsaw (or set
CHAINSAW_SWITCHORDER_DIR). All participant output goes to pytest's temp directory.
"""
import os
import random
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pandas as pd
import pytest

from chainsaw import exp_utils, instructions, io_utils
from psychopy import event, visual


@pytest.fixture
def switchorder_root():
    root = Path(os.environ.get('CHAINSAW_SWITCHORDER_DIR',
                               Path(__file__).resolve().parents[2] / 'exp_switchorder'))
    if not (root / 'run.py').is_file():
        pytest.skip('requires the exp_switchorder checkout')
    pytest.importorskip('openpyxl')
    return root


def load_source(name, path):
    # Avoid writing bytecode into the external checkout.
    module = ModuleType(name)
    module.__file__ = str(path)
    exec(compile(path.read_text(encoding='utf-8'), str(path), 'exec'), module.__dict__)
    return module


@pytest.mark.parametrize('language,colorblind,use_box,test_mode', [
    ('eng', True, False, False),
    ('pl', False, True, False),
    # Short mode still loads all instruction pages for each variant.
    ('eng', False, True, True),
    ('eng', False, False, True),
    ('eng', True, True, True),
    ('pl', False, False, True),
])
def test_complete_switchorder_run(switchorder_root, tmp_path, monkeypatch,
                                  devices, dialog, language, colorblind, use_box, test_mode):
    random.seed(14)
    np.random.seed(14)
    experiments = []
    displayed_paths = set()
    phases = []

    class ImageStim(devices.Stimulus):
        def __init__(self, win, image, **kwargs):
            path = Path(image)
            assert path.is_file(), f'Missing experiment asset: {path}'
            displayed_paths.add(path)
            super().__init__(win, image=image, **kwargs)

    class Pie(devices.Stimulus):
        def setEnd(self, angle):
            self.end = angle

    class CPod:
        def __init__(self):
            self.sent = []
        def __str__(self):
            return 'Cedrus C-POD'
        def set_pulse_duration(self, value):
            self.pulse_duration = value
        def activate_line(self, bitmask):
            self.sent.append(bitmask)

    def selected_key(exp):
        row = exp.trials.iloc[exp.current_idx]
        answer = 'yes' if row.correct_response == 'right' else 'no'
        # Exercise both feedback outcomes, without changing the procedure.
        if exp.current_idx % 3 == 0:
            answer = 'no' if answer == 'yes' else 'yes'
        return exp.resp_inv_mapping[answer]

    class ResponseBox(devices.Cedrus):
        def reset_rt_timer(self):
            super().reset_rt_timer()
            self.origin = devices.Clock.now
            self.emitted = False
        def poll_for_response(self):
            if not experiments or self.emitted:
                return
            exp = experiments[-1]
            if exp.trigger_log['trigger'] and exp.trigger_log['trigger'][-1] == 240:
                elapsed = devices.Clock.now - self.origin
                if elapsed >= 0.05:
                    self.response_queue.append({'key': selected_key(exp),
                                                 'pressed': True, 'time': elapsed * 1000})
                    self.emitted = True

    box, cpod = ResponseBox(), CPod()
    xid = ModuleType('pyxid2')
    xid.get_xid_devices = lambda: [cpod, box] if use_box else [cpod]
    monkeypatch.setitem(sys.modules, 'pyxid2', xid)
    monkeypatch.setattr(visual, 'Window', lambda **kwargs: devices.Window(1 / 60), raising=False)
    monkeypatch.setattr(visual, 'ImageStim', ImageStim)
    monkeypatch.setattr(visual, 'Pie', Pie, raising=False)
    dialog({'ID': 'integration', 'gender': 'female',
            'language': language, 'colorblind': colorblind})

    def get_keys(keyList=None, timeStamped=False, **kwargs):
        if not keyList or keyList == ['escape']:
            return []  # keyboard clearing, quit polling, and forced-break polling
        exp = experiments[-1]
        if timeStamped and timeStamped.getTime() >= 0.05:
            return [(selected_key(exp), timeStamped.getTime())]
        return []

    monkeypatch.setattr(event, 'getKeys', get_keys)
    monkeypatch.setattr(event, 'waitKeys',
                        lambda keyList=None, **kwargs: [keyList[-1] if keyList else 'space'])
    original_wait = io_utils.waitKeys
    def wait_keys(device, keyList=None, timeStamped=False):
        if device is not None:
            device.response_queue.append({'key': keyList[-1] if keyList else 3,
                                           'pressed': True, 'time': 100})
        return original_wait(device, keyList=keyList, timeStamped=timeStamped)
    for module in (io_utils, exp_utils, instructions):
        monkeypatch.setattr(module, 'waitKeys', wait_keys)

    exp_module = load_source('switchorder_exp', switchorder_root / 'exp.py')
    class TestExperiment(exp_module.ManipordExperiment):
        def __init__(self, base_dir):
            super().__init__(base_dir)
            self.data_dir = tmp_path
            experiments.append(self)
        def show_all_trials(self, **kwargs):
            phases.append(kwargs['subject_postfix'])
            return super().show_all_trials(**kwargs)

    monkeypatch.setitem(sys.modules, 'exp', exp_module)
    monkeypatch.setattr(sys, 'path', sys.path.copy())
    runner = load_source('switchorder_run', switchorder_root / 'run.py')
    runner.ManipordExperiment = TestExperiment
    with pytest.raises(SystemExit):
        runner.run(test=test_mode)

    assert phases == (['_main_I', '_main_II'] if test_mode else
                      ['_train01', '_train02', '_main_I', '_main_II'])
    expected = {'_main_I': range(1, 3 if test_mode else 27),
                '_main_II': range(71 if test_mode else 27, 73)}
    if not test_mode:
        expected.update({'_train01': range(1, 6), '_train02': range(1, 11)})
    exp = experiments[-1]
    for postfix, identifiers in expected.items():
        saved = pd.read_csv(tmp_path / f'{exp.session_files.stem}{postfix}.csv')
        trial_col = 'trial_number' if postfix == '_train01' else 'trial'
        assert saved[trial_col].tolist() == list(identifiers)
        assert saved.RT.between(0.05, 0.07).all()
        assert saved.ifcorrect.notna().all()
        assert (saved.time_end > saved.time_start).all()
        log = pd.read_csv(tmp_path / f'{exp.session_files.stem}{postfix}_trig.log')
        assert log.loc[log.trigger == 240, 'trial'].tolist() == list(identifiers)
        assert log.trigger.isin([244, 245]).sum() == len(identifiers)
        assert log.trigger.isin([241, 242]).sum() == len(identifiers)

    assert exp.stim['feedback_correct'].radius == pytest.approx(0.1)
    assert exp.stim['feedback_incorrect'].radius == pytest.approx(0.1)
    assert exp.settings['resp_keys'] == ['f', 'j']
    assert exp.settings['resp_keys_box'] == [2, 3]
    assert cpod.sent.count(240) == sum(len(ids) for ids in expected.values())
    assert any('before_main' in str(path) for path in displayed_paths)


def test_real_design_rotations_preserve_trial_contents(switchorder_root):
    from chainsaw import gentri_utils
    original = pd.read_excel(switchorder_root / 'design_main_l3.xlsx')
    columns = ['img_01_idx', 'img_02_idx', 'img_03_idx', 'right_img_idx']
    base = original.set_index('Unnamed: 0').sort_index()
    conditions = ['load', 'load_cue', 'manip_cue', 'correct_response', 'query_text']
    # These seeds exercise all four stimulus shifts on the real design.
    for seed in (0, 1, 2, 5):
        random.seed(seed)
        rotated, shift = gentri_utils.rotate_stim_index(original.copy(), columns)
        for column in columns:
            values = original[column]
            expected = values.where(values < 0, (values + shift) % 4)
            pd.testing.assert_series_equal(rotated[column], expected)
        for column in ['load', 'load_cue', 'manip_cue']:
            rotated, _ = gentri_utils.rotate_conditions(rotated, column)
        assert rotated.trial.tolist() == list(range(1, 73))
        # Unnamed: 0 is the workbook's stable row identifier.
        aligned = rotated.set_index('Unnamed: 0').sort_index()
        pd.testing.assert_frame_equal(aligned[conditions], base[conditions])
