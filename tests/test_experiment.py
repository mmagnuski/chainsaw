from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from chainsaw.exp_utils import Experiment, get_frame_time, seconds_to_frames
from chainsaw import io_utils as io


def trials(exp, identifiers=(1, 2, 3), correctness='ifcorrect'):
    exp.trials = pd.DataFrame({'trial': identifiers, correctness: True, 'RT': 0.2})
    exp.reset_beh()
    shown = []
    exp.show_trial = lambda row, **kwargs: shown.append(row.trial)
    return shown


def test_response_setup_is_repeatable(exp):
    original = list(exp.settings['resp_keys'])
    triggers = exp.triggers.copy()
    exp.set_responses(xid_devices=[])
    assert exp.settings['resp_keys'] == original == ['f', 'j']
    assert exp.resp_keys == ['f', 'j', 'q']
    assert exp.settings['resp_names'] == ['yes', 'no']
    assert exp.triggers == triggers


def test_response_trigger_mapping_handles_overlapping_names(exp):
    exp.settings.update(resp_keys=['right', 'left'], resp_names=['left', 'right'],
                         triggers={'left': 1, 'right': 2})
    exp.set_responses(xid_devices=[])
    assert exp.triggers == {'right': 1, 'left': 2, 'q': 0}


@pytest.mark.parametrize('configured_trigger', [None, 0, 243])
def test_quit_trigger_default_and_explicit_override(exp, configured_trigger):
    if configured_trigger is not None:
        exp.settings['triggers']['q'] = configured_trigger
    original = exp.settings['triggers'].copy()
    for _ in range(2):
        exp.set_responses(xid_devices=[])
        assert exp.triggers['q'] == (0 if configured_trigger is None else configured_trigger)
    assert exp.settings['triggers'] == original


def test_disabled_quit_does_not_add_default_trigger(exp):
    exp.quitopt['enable'] = False
    exp.set_responses(xid_devices=[])
    assert 'q' not in exp.triggers


def test_direct_and_named_compound_stimuli_draw(exp, devices):
    stimulus = devices.Stimulus(exp.window)
    exp.show_element(stimulus, time=2)
    assert stimulus.draw_count == 2
    exp.stim['cross'] = [stimulus, devices.Stimulus(exp.window)]
    exp.show_element('cross', time=3)
    assert stimulus.draw_count == 5
    assert exp.stim['cross'][1].draw_count == 3


def test_nested_stimulus_input_is_not_supported(exp, devices):
    stimulus = devices.Stimulus(exp.window)
    with pytest.raises(TypeError, match='Nested stimulus lists'):
        exp.show_element([stimulus, ['fix']], time=2)


@pytest.mark.parametrize('trigger', [False, None])
def test_clock_reset_without_trigger(exp, devices, trigger):
    devices.Clock.now = 10
    stimulus = devices.Stimulus(exp.window)
    exp.show_element(stimulus, time=2, reset_clock=True, trigger=trigger)
    assert exp.clock.getLastResetTime() == pytest.approx(10.01)
    assert exp.clock.getTime() == pytest.approx(0.01)
    assert exp.trigger_log['trigger'] == []


def test_trigger_and_reset_share_first_flip(exp, devices):
    devices.Clock.now = 5
    exp.show_element('fix', reset_clock=True, trigger_off_time=2)
    assert exp.trigger_log['trigger'] == [11, 0]
    assert exp.trigger_log['time'] == pytest.approx([5.01, 5.03])
    assert exp.clock.getLastResetTime() == pytest.approx(5.01)
    assert exp.stim['fix'].draw_count == 4


def test_trigger_timestamp_on_flip_and_write_at_trial_end(exp, devices):
    with exp.log_triggers('_main') as postfix:
        path = exp.data_dir / f'{exp.session_files.stem}_main_trig.log'
        io.set_trigger(exp, 150)
        assert not exp.trigger_log['trigger']
        exp.window.flip()
        sent_at = exp.exp_clock.getTime()
        assert exp.trigger_log['time'] == [sent_at]
        devices.Clock.now += 3
        trials(exp, [1])

        def show_trial(row):
            io.register_trigger(exp, 240)
            assert not path.exists()

        exp.show_trial = show_trial
        exp.show_all_trials(subject_postfix=postfix)
        saved = pd.read_csv(path)
        assert saved.trigger.tolist() == [150, 240]
        assert saved.time.iloc[0] == pytest.approx(sent_at)
        io.register_trigger(exp, 153)
        assert pd.read_csv(path).trigger.tolist() == [150, 240]
    assert pd.read_csv(path).trigger.tolist() == [150, 240, 153]


def test_quit_during_instructions_saves_marker(exp):
    with pytest.raises(SystemExit), exp.log_triggers('_main'):
        io.register_trigger(exp, 150)
        raise SystemExit
    path = exp.data_dir / f'{exp.session_files.stem}_main_trig.log'
    with exp.log_triggers('_main'):
        io.register_trigger(exp, 152)
        assert pd.read_csv(path).trigger.tolist() == [150]
    assert pd.read_csv(path).trigger.tolist() == [150, 152]


def test_response_clock_reset_precedes_trigger_timestamp(exp, devices):
    def slow_reset():
        devices.Clock.now += 1

    before = exp.exp_clock.getTime()
    io.register_trigger(exp, 240, clock=SimpleNamespace(reset_rt_timer=slow_reset))
    assert exp.trigger_log['time'] == pytest.approx([before + 1])


def test_zero_duration_does_not_queue_trigger_or_reset(exp):
    exp.show_element('fix', time=0, reset_clock=True)
    assert not exp.window.callbacks
    assert exp.window.flips == 0
    assert not exp.trigger_log['trigger']


def test_window_replacement_updates_times_and_stimuli(exp, devices):
    exp.set_window(devices.Window(), frame_time=0.02)
    assert exp.times['digit'] == 8
    new = devices.Window()
    exp.set_window(new, frame_time=0.01)
    assert exp.times['digit'] == 15
    assert exp.stim['fix'].win is new
    assert exp.settings['times']['digit'] == 0.15


def test_window_replacement_accepts_stim_dictionary_with_colors(exp, devices):
    exp.stim['pink'] = [0.436, -1., 0.436]
    exp.set_window(devices.Window(), frame_time=0.01)
    assert exp.stim['pink'] == [0.436, -1., 0.436]


def test_empty_and_completed_trials_are_noops(exp):
    shown = trials(exp, [])
    exp.show_all_trials()
    assert shown == []
    shown = trials(exp)
    exp.show_all_trials()
    exp.show_all_trials()
    assert shown == [1, 2, 3]


def test_trial_range_and_headers(exp):
    shown = trials(exp)
    exp.show_all_trials(start_from=2, stop_after=3)
    assert shown == [2, 3]
    saved = pd.read_csv(exp.data_dir / f'{exp.session_files.stem}.csv')
    assert saved.trial.tolist() == [2, 3]
    with pytest.raises(ValueError, match='precedes'):
        exp.show_all_trials(start_from=3, stop_after=1)
    with pytest.raises(ValueError, match='exactly one'):
        exp.show_all_trials(start_from=100)


def test_skipping_trials_after_an_earlier_save(exp):
    shown = trials(exp)
    exp.show_all_trials(stop_after=1)
    exp.show_all_trials(start_from=3)
    assert shown == [1, 3]
    assert pd.read_csv(exp.data_dir / f'{exp.session_files.stem}.csv').trial.tolist() == [1, 3]


def test_phase_saves_follow_completed_trials(exp):
    trials(exp, [1, 2, 3, 4, 5])
    exp.show_trial = lambda row, **kwargs: io.register_trigger(exp, 100 + row.trial)
    exp.show_all_trials(stop_after=2, subject_postfix='_I')
    stem = exp.session_files.stem
    io.save_beh_data(exp, postfix='_II')
    assert not (exp.data_dir / f'{stem}_II.csv').exists()

    io.register_trigger(exp, 153)  # break trigger belongs to the next phase
    exp.show_all_trials(start_from=4, stop_after=4, subject_postfix='_II')
    exp.show_all_trials(start_from=5, subject_postfix='_I')
    for phase, completed, triggers in [('I', [1, 2, 5], [101, 102, 105]),
                                       ('II', [4], [153, 104])]:
        data = pd.read_csv(exp.data_dir / f'{stem}_{phase}.csv')
        log = pd.read_csv(exp.data_dir / f'{stem}_{phase}_trig.log')
        assert data.trial.tolist() == completed
        assert log.trigger.tolist() == triggers


def test_csv_append_allows_changed_columns(exp):
    trials(exp, [1])
    exp.show_all_trials()
    path = exp.data_dir / f'{exp.session_files.stem}.csv'
    original = path.read_bytes()
    exp.reset_beh()
    exp.beh['new_measure'] = 1.2
    exp.show_all_trials()
    updated = path.read_bytes()
    assert updated.startswith(original)
    assert len(updated) > len(original)


def test_exhausted_staircase_does_not_skip_trial(exp):
    shown = trials(exp)
    staircase = SimpleNamespace(next=lambda: next(iter(())))
    exp.show_all_trials(staircase=staircase, staircase_param='intensity')
    assert exp.current_idx == -1
    assert shown == []
    exp.show_all_trials()
    assert shown == [1, 2, 3]


def test_staircase_ignores_missing_responses(exp):
    trials(exp)
    exp.beh['ifcorrect'] = np.nan
    exp.beh['RT'] = np.nan
    responses = []
    staircase = SimpleNamespace(next=lambda: 0.4, addResponse=responses.append)
    exp.show_all_trials(staircase=staircase, staircase_param='intensity',
                        staircase_ignore_na=True)
    assert responses == []
    assert exp.current_idx == 2


def test_training_uses_presented_rows_and_prefixed_correctness(exp):
    shown = trials(exp, ['z', 'a', 'b'], correctness='choice_ifcorrect')
    exp.show_all_trials(stop_at_corr=1, n_consecutive=2,
                        correctness_column='choice_ifcorrect')
    assert shown == ['z', 'a']


def test_correctness_column_is_validated_before_trials(exp):
    shown = trials(exp)
    with pytest.raises(TypeError, match='correctness_column'):
        exp.show_all_trials(stop_at_corr=1, correctness_column=None)
    assert shown == []


def test_trials_added_during_presentation_are_shown(exp):
    shown = trials(exp, [1])
    def append_trial(experiment):
        if experiment.current_idx == 0:
            experiment.trials.loc[1] = [2, True, 0.2]
            experiment.beh.loc[1] = [2, True, 0.2]
    exp.show_all_trials(post_tri_fun=append_trial)
    assert shown == [1, 2]


def test_empty_trigger_logs_and_reset_append_cleanly(exp):
    trials(exp, [1])
    io.save_trigger_log(exp)
    io.save_trigger_log(exp)
    io.register_trigger(exp, 10)
    io.save_trigger_log(exp)
    io.save_trigger_log(exp, postfix='_II')
    assert not (exp.data_dir / f'{exp.session_files.stem}_II_trig.log').exists()
    io.register_trigger(exp, 11)
    io.save_trigger_log(exp, postfix='_II')
    exp.reset_beh()
    io.register_trigger(exp, 20)
    io.save_trigger_log(exp)
    saved = pd.read_csv(exp.data_dir / f'{exp.session_files.stem}_trig.log')
    assert saved.trigger.tolist() == [10, 20]
    assert pd.read_csv(exp.data_dir / f'{exp.session_files.stem}_II_trig.log').trigger.tolist() == [11]


@pytest.mark.parametrize('legacy,age,gender,additional,fields', [
    (True, True, True, None, ['age', 'gender', 'skip training']),
    (False, False, False, False, []),
    (False, True, False, {'language': ['eng', 'pl']}, ['age', 'language']),
    (True, False, True, False, ['gender']),
])
def test_dialog_labels_and_trigger_toggle(exp, dialog, devices, monkeypatch,
                                          legacy, age, gender, additional, fields):
    answers = {'ID': 's01', 'age': 30, 'gender': 'female', 'language': 'pl',
               'skip training': False, 'send_triggers': True}
    shown = dialog(answers, list if legacy else devices.IndexDict)
    calls = []
    monkeypatch.setattr(exp, 'set_triggers', lambda: calls.append(exp.send_triggers))
    exp.get_subject_info(age=age, gender=gender, additional=additional)
    assert shown == ['ID', *fields, 'send_triggers']
    demographics = {key: answers[key] for key in fields if key in ('age', 'gender')}
    assert exp.subject == {'id': 's01', **demographics}
    for key in ('skip training', 'language'):
        if key in fields:
            assert exp.settings[key] == answers[key]
    if isinstance(additional, dict):
        assert additional == {'language': ['eng', 'pl']}
    assert calls == [True]


def test_break_text_overrides(exp):
    exp.present_break(text='Take a break', text_params={'color': 'white', 'pos': (0, 1)})


def test_infinite_times_and_failed_refresh_measurement():
    assert seconds_to_frames({'a': np.inf, 'b': 'inf', 'c': [0.1, 0.2]}, 0.01) == {
        'a': np.inf, 'b': np.inf, 'c': [10, 20]}
    with pytest.raises(RuntimeError, match='refresh rate'):
        get_frame_time(SimpleNamespace(getActualFrameRate=lambda **kwargs: None))
    with pytest.raises(ValueError, match='positive'):
        seconds_to_frames({'a': 1}, 0)


def test_frame_measurement_suppresses_psychopy_message():
    def measure(nIdentical, nMaxFrames, infoMsg=None):
        assert (nIdentical, nMaxFrames, infoMsg) == (25, 250, '')
        return 60

    assert get_frame_time(SimpleNamespace(getActualFrameRate=measure)) == pytest.approx(1 / 60)


def test_frame_measurement_supports_legacy_psychopy_signature():
    def measure(nIdentical, nMaxFrames):
        assert (nIdentical, nMaxFrames) == (25, 250)
        return 60

    assert get_frame_time(SimpleNamespace(getActualFrameRate=measure)) == pytest.approx(1 / 60)


@pytest.mark.parametrize('duration', [0, 0.001, 0.005, '0', '0.001'])
def test_duration_conversion_warns_and_clamps_zero_frames(duration):
    with pytest.warns(UserWarning, match="'fix'.*rounds to 0 frames.*using 1 frame"):
        assert seconds_to_frames({'fix': duration}, 0.01) == {'fix': 1}


def test_duration_conversion_clamps_each_list_entry_without_mutating_settings():
    settings = {'fix': [0, 0.001, 0.02, np.inf]}
    with pytest.warns(UserWarning, match='using 1 frame') as caught:
        converted = seconds_to_frames(settings, 0.01)
    assert len(caught) == 2
    assert converted == {'fix': [1, 1, 2, np.inf]}
    assert settings == {'fix': [0, 0.001, 0.02, np.inf]}


@pytest.mark.parametrize('duration', [-0.001, -np.inf, np.nan])
def test_invalid_durations_are_not_clamped(duration):
    with pytest.raises(ValueError, match='nonnegative'):
        seconds_to_frames({'fix': duration}, 0.01)


def test_rounded_zero_duration_presents_one_frame(exp, devices):
    exp.settings['times']['fix'] = 0.001
    with pytest.warns(UserWarning, match="'fix'.*using 1 frame"):
        exp.set_window(devices.Window(), frame_time=0.01)
    before = exp.window.flips
    exp.show_element('fix', reset_clock=True)
    assert exp.times['fix'] == 1
    assert exp.window.flips == before + 1
    assert exp.stim['fix'].draw_count == 1
    assert exp.trigger_log['trigger'] == [11]
    assert not exp.window.callbacks


def test_sessions_in_same_minute_keep_existing_data(tmp_path, monkeypatch):
    from datetime import datetime
    from chainsaw import session_files

    class FixedTime(datetime):
        @classmethod
        def now(cls):
            return cls(2026, 5, 1, 13, 45)

    monkeypatch.setattr(session_files, 'datetime', FixedTime)
    directory = tmp_path / 'data'
    for number, suffix in enumerate(('', '_02', '_03'), 1):
        session = session_files.SessionFiles(directory, 's01', excel=True)
        assert session.stem == 's01_20260501_1345' + suffix
        session.save_snapshot(pd.DataFrame({'trial': [number]}))
    for number, csv in enumerate(sorted(directory.glob('*.csv')), 1):
        assert pd.read_csv(csv).trial.tolist() == [number]
        assert pd.read_excel(csv.with_suffix('.xlsx')).trial.tolist() == [number]
