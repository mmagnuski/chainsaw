"""Headless unit-test doubles; these tests do not validate physical hardware."""
from shutil import copyfile
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest


class IndexDict(dict):
    """Match PsychoPy's dict with backward-compatible positional access."""

    def __getitem__(self, key):
        if isinstance(key, int) and key < len(self) and key not in self:
            return list(self.values())[key]
        return super().__getitem__(key)


class Clock:
    now = 0.0

    def __init__(self):
        self.reset_count = 0
        self.reset()

    def reset(self):
        self.origin = Clock.now
        self.reset_count += 1

    def getTime(self):
        return Clock.now - self.origin

    def getLastResetTime(self):
        return self.origin


class Window:
    def __init__(self, frame_time=0.01):
        self.frame_time = frame_time
        self.mouseVisible = True
        self.callbacks = []
        self.flips = 0

    def callOnFlip(self, func, *args, **kwargs):
        self.callbacks.append((func, args, kwargs))

    def flip(self):
        Clock.now += self.frame_time
        self.flips += 1
        callbacks, self.callbacks = self.callbacks, []
        for func, args, kwargs in callbacks:
            func(*args, **kwargs)

    def getActualFrameRate(self, **kwargs):
        return 1 / self.frame_time


class Stimulus:
    def __init__(self, win, text=None, **kwargs):
        self.win, self.text = win, text
        self.autoDraw = False
        self.draw_count = 0
        self.__dict__.update(kwargs)

    def draw(self):
        self.draw_count += 1

    def setText(self, text):
        self.text = text


class KeyPress:
    def __init__(self, code, tDown, name=None):
        self.name = code if name is None else name
        self.tDown = tDown
        self.rt = tDown
        self.duration = None


class Keyboard:
    def __init__(self, backend='ptb'):
        self.clock = Clock()
        self.keys = []
        self.cleared = False
        self.backend = backend

    def getBackend(self):
        return self.backend

    def getKeys(self, keyList=None, waitRelease=True):
        keys = [key for key in self.keys
                if (keyList is None or key.name in keyList)
                and (not waitRelease or key.duration is not None)]
        self.keys = [key for key in self.keys if key not in keys]
        return keys

    def waitKeys(self, **kwargs):
        return self.getKeys(**kwargs)

    def clearEvents(self):
        self.keys = []
        self.cleared = True


class Cedrus:
    def __init__(self, responses=()):
        self.response_queue = list(responses)
        self.resets = 0

    def __str__(self):
        return 'Cedrus RB-740'

    def is_response_device(self):
        return True

    def reset_base_timer(self):
        pass

    def reset_rt_timer(self):
        self.resets += 1

    def poll_for_response(self):
        pass

    def has_response(self):
        return bool(self.response_queue)

    def get_next_response(self):
        return self.response_queue.pop(0)

    def clear_response_queue(self):
        self.response_queue.clear()


def quit_exp():
    raise SystemExit


def wait(seconds):
    Clock.now += seconds


# Install only the interfaces exercised by unit tests, without importing the GUI.
for name in ('psychopy', 'psychopy.visual', 'psychopy.event', 'psychopy.core',
             'psychopy.gui', 'psychopy.clock', 'psychopy.hardware',
             'psychopy.hardware.keyboard'):
    module = ModuleType(name)
    sys.modules[name] = module
    if '.' in name:
        parent, attr = name.rsplit('.', 1)
        setattr(sys.modules[parent], attr, module)

from psychopy import core, event, visual
from psychopy.hardware import keyboard

core.Clock = sys.modules['psychopy.clock'].Clock = Clock
core.quit, core.wait = quit_exp, wait
keyboard.Keyboard, keyboard.KeyPress = Keyboard, KeyPress
for name in ('TextStim', 'ImageStim', 'Circle', 'ShapeStim', 'Rect'):
    setattr(visual, name, Stimulus)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from chainsaw.exp_utils import Experiment


@pytest.fixture(autouse=True)
def reset_doubles(monkeypatch):
    Clock.now = 0
    monkeypatch.setattr(event, 'getKeys', lambda **kwargs: [], raising=False)
    monkeypatch.setattr(event, 'waitKeys', lambda **kwargs: ['space'], raising=False)


@pytest.fixture
def exp(tmp_path):
    copyfile(Path(__file__).resolve().parents[1] / 'settings.yaml', tmp_path / 'settings.yaml')
    experiment = Experiment(tmp_path, xid_devices=[])
    experiment.window = Window()
    experiment.frame_time = 0.01
    experiment.times = {'fix': 4}
    experiment.stim = {'fix': Stimulus(experiment.window)}
    experiment.subject = {'id': 'test'}
    return experiment


@pytest.fixture
def dialog(monkeypatch):
    """Supply participant answers using either PsychoPy dialog data format."""
    from psychopy import gui

    def install(answers, data_type=IndexDict):
        fields = []

        class Dialog:
            OK = True

            def __init__(self, **kwargs):
                self.data = data_type()

            def addText(self, *args, **kwargs):
                pass

            show = addText

            def addField(self, name, initial=None, choices=None):
                fields.append(name)
                value = answers.get(name, choices[0] if choices else initial)
                if isinstance(self.data, list):
                    self.data.append(value)
                else:
                    self.data[name] = value

        monkeypatch.setattr(gui, 'Dlg', Dialog, raising=False)
        return fields
    return install


@pytest.fixture
def devices():
    return SimpleNamespace(IndexDict=IndexDict, Clock=Clock, Window=Window, Stimulus=Stimulus,
                           Keyboard=Keyboard, KeyPress=KeyPress, Cedrus=Cedrus)
