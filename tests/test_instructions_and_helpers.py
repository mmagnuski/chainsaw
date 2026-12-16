import ctypes
from types import SimpleNamespace

import pandas as pd
import pytest
from chainsaw import util
from chainsaw.exp import Experiment as LegacyExperiment
from chainsaw.exp import s2frames
from chainsaw.instructions import InstructionPage, Instructions, read_txt_instructions
from chainsaw.stim_utils import feedback_circles


@pytest.mark.parametrize('text, expected', [
    ('\n[page01]\nFirst\n[page02]\nSecond', ['First\n', 'Second']),
    ('[page]\nOne page', ['One page']),
    ('[page01]\n[page02]\nSecond', ['', 'Second']),
])
def test_instruction_text_pages(tmp_path, text, expected):
    path = tmp_path / 'instructions.txt'
    path.write_text(text)
    assert read_txt_instructions(path, {}) == expected


@pytest.mark.parametrize('text, error', [
    ('First\n[page02]\nSecond', 'before the first page marker'),
    ('One page', 'before the first page marker'),
    ('', 'no page markers'),
    ('[page01 trailing text', 'Malformed page marker'),
])
def test_invalid_instruction_text_is_rejected(tmp_path, text, error):
    path = tmp_path / 'instructions.txt'
    path.write_text(text)
    with pytest.raises(ValueError, match=error):
        read_txt_instructions(path, {})


def test_callable_instruction_pages_and_regeneration(devices):
    class Demo:
        count = 0

        def show(self):
            self.count += 1
            return 'finish'

    demo = Demo()

    navigation = {'space': 'next'}
    instructions = Instructions(devices.Window(), [demo.show],
                                navigation=navigation, finish_key='f')
    instructions.generate()
    instructions.generate()
    assert len(instructions.pages) == 1
    assert navigation == {'space': 'next'}
    assert instructions.show_page() == 'next'
    instructions.present()
    assert demo.count == 2
    with pytest.raises(ValueError):
        instructions.present(start=0, stop=2)


def test_composed_page_and_navigation_stimuli(devices):
    page_stim = devices.Stimulus(devices.Window())
    next_stim = devices.Stimulus(page_stim.win)
    page = InstructionPage(page_stim)
    instructions = Instructions(
        page_stim.win, [page], navigation={'space': 'next'},
        navigation_stimuli={'next': next_stim})
    instructions.generate()
    instructions.present()
    assert page_stim.draw_count == 1
    assert next_stim.draw_count == 1


def test_previous_remains_available_on_first_page(devices, monkeypatch):
    page = InstructionPage(devices.Stimulus(devices.Window()))
    instructions = Instructions(page.stimuli[0].win, [page])
    instructions.generate()
    monkeypatch.setattr(
        'chainsaw.instructions.waitKeys', lambda *args, **kwargs: 'left')
    assert instructions.show_page(page_num=0) == 'prev'


def test_path_instruction_file_and_substitution(tmp_path, devices):
    path = tmp_path / 'instructions.txt'
    path.write_text('[page]\nPress {next}.')
    instructions = Instructions(devices.Window(), path)
    instructions.generate()
    assert instructions.pages[0].text == 'Press right.'


def test_feedback_preserves_historical_size(devices):
    correct, incorrect = feedback_circles(devices.Window(), radius=1.2)
    assert correct.radius == incorrect.radius == 0.6


@pytest.mark.parametrize('path, expected', [
    ('/tmp/data/file.csv', '/tmp/data'), ('file.csv', ''),
    (r'C:\data\file.csv', r'C:\data'),
])
def test_file_path(path, expected):
    assert util.file_path(path) == expected


def test_legacy_triggers_and_progressbar(monkeypatch, devices):
    sent = []
    monkeypatch.setattr(ctypes, 'windll', SimpleNamespace(inpout32=SimpleNamespace(
        Out32=lambda address, code: sent.append((address, code)))), raising=False)
    monkeypatch.setattr(util.time, 'sleep', lambda seconds: None)
    settings = {'send_triggers': False, 'port_address': '0x378'}
    assert util.test_triggers(settings) is False
    assert not sent
    settings['send_triggers'] = True
    assert util.test_triggers(settings)
    util.send_trigger(settings, 12)
    assert sent == [(0x378, 111), (0x378, 0), (0x378, 12)]
    border, fill = util.progressbar(devices.Window(), width=100, height=8,
                                    pos=(10, 20), perc=0.5)
    assert border.pos == (10, 20)
    assert fill.width == 50
    assert fill.height == 8
    assert fill.pos == (-15, 20)


def test_legacy_experiment_uses_working_implementation(exp, devices):
    legacy = LegacyExperiment(exp.base_dir, frame_time=0.01)
    legacy.set_window(devices.Window())
    assert legacy.times['digit'] == 15
    assert s2frames({'fix': [0.1, 0.2]}, 0.01) == {'fix': [10, 20]}
    legacy.subject = {'id': 'legacy'}
    legacy.df = pd.DataFrame({'trial': [1]})
    legacy.save_data()
    assert pd.read_csv(legacy.session_files.path('.csv')).trial.tolist() == [1]
