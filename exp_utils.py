import inspect
import os
import random
import warnings
import os.path as op
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd

from psychopy import visual, event, core, gui

# experiment-specific libraries:
from .session_files import SessionFiles
from .io_utils import read_settings as load_settings
from .io_utils import (check_quit, set_trigger, set_up_triggers,
                       set_up_response_box, save_beh_data, save_trigger_log,
                       waitKeys, wait_on_screen, getKeys, CedrusResponseBox,
                       get_device_clock, DEFAULT_CPOD_PULSE_MS)
from .io_utils import reset_clock as reset_response_clock
from .response_box import ResponseBoxDisconnected


def resolve_stimuli(elements, stimulus_lookup):
    """Resolve stimulus names and objects into a flat list for drawing.

    Parameters
    ----------
    elements : list or tuple
        Flat collection accepted by :meth:`Experiment.show_element`. Each item
        must be either a stimulus object or a string key in ``stimulus_lookup``.
        An empty string is omitted, allowing a timed blank presentation.
    stimulus_lookup : mapping
        Mapping from stimulus names to stimulus objects. A named entry may hold
        a flat list or tuple of objects, as used for a fixation cross composed
        of two shapes.

    Returns
    -------
    list
        Flat list of stimulus objects to draw on every presentation frame.

    Raises
    ------
    KeyError
        If a nonempty stimulus name is absent from ``stimulus_lookup``.
    TypeError
        If ``elements`` directly contains a nested list or tuple. Lists stored
        under a stimulus name are supported, but are not resolved recursively.
    """
    resolved = []
    for item in elements:
        if isinstance(item, (list, tuple)):
            raise TypeError('Nested stimulus lists are not supported.')
        if isinstance(item, str):
            if item == '':
                continue
            item = stimulus_lookup[item]
            if isinstance(item, (list, tuple)):
                resolved.extend(item)
                continue
        resolved.append(item)
    return resolved


class Experiment(object):
    def __init__(self, base_dir, settings=None, xid_devices=None,
                 set_triggers=True):
        self.window = None
        self.frame_time = None
        self.trials = None
        self.beh = None

        # row indices of last save - used to save only the new rows
        # `self.current_idx` is used to track which trial should be shown next
        # (the next one is current_idx + 1, which evaluates to 0 for first
        #  trial)
        # document how current_idx and current_trial (and current_loc) are used!
        self.last_beh_save = 0
        self.last_log_save = 0
        self.trigger_log = {'time': [], 'trigger': [], 'trial': []}
        self.current_idx = -1
        self.current_trial = 0
        self._completed_trial_indices = []

        base_dir = Path(base_dir)
        self.base_dir = base_dir
        self._session_files = None
        self.data_dir = base_dir / 'data'

        # TODO: move this to save time?
        # if data dir does not exist -> create
        if not self.data_dir.exists():
            self.data_dir.mkdir(parents=True, exist_ok=True)

        # TODO: maybe add support for img_dir, but it is not necessary now
        # self.image_dir = base_dir / 'img'

        # load settings
        settings = settings if settings is not None else 'settings.yaml'
        config_file = base_dir / settings
        read_settings(self, config_file)

        # setup responses
        self.devices = None
        self.set_responses(xid_devices=xid_devices)

        # create two clocks, the `self.clock` is used to track time elapsed
        # from presentation of experimental stimuli while the `self.exp_clock`
        # is only used to measure global experiment time (time that passed
        # from experiment start).
        self.clock = core.Clock()
        self.exp_clock = core.Clock()

        # port stuff
        # ----------
        if set_triggers:
            self.set_triggers()

    @property
    def session_files(self):
        subject_id = str(self.subject['id'])
        session = self._session_files
        if (session is None or session.subject_id != subject_id
                or session.directory != Path(self.data_dir).resolve()):
            self._session_files = SessionFiles(self.data_dir, subject_id, base_dir=self.base_dir)
        return self._session_files

    def create_stimuli(self, window):
        '''Create stimuli used in the experiment. You need to override this
        method in your own experiment class (inheriting from Experiment).'''
        pass

    @contextmanager
    def log_triggers(self, postfix=''):
        """Save markers outside trials when leaving a phase, even on quit.

        Pass the yielded postfix to show_all_trials for the usual trial-end saves.
        """
        try:
            yield postfix
        finally:
            save_trigger_log(self, postfix=postfix)

    def reset_beh(self):
        '''Reset trial counters and the behavioral data table.

        Also copies trials dataframe as self.beh, which is used for behavioral
        data storage and saving. Should be used whenever self.trials is replaced
        with another dataframe.
        '''
        self.last_beh_save = 0
        self.current_idx = -1
        self.current_trial = 0
        # self.current_loc?
        self._completed_trial_indices = []
        self.beh = self.trials.copy()
        if getattr(self, 'settings', {}).get('recover_response_box'):
            # CSV rows are appended individually, including when trial one fails.
            for name in ('time_start', 'key', 'resp', 'ifcorrect', 'RT', 'time_end'):
                if name not in self.beh:
                    dtype = object if name in ('key', 'resp', 'ifcorrect') else float
                    self.beh[name] = pd.Series(index=self.beh.index, dtype=dtype)
            self.beh['device_interrupted'] = False
            self.beh['response_box_error'] = ''

    # TODO - if more than two times in list - draw one of the elements
    #        so one value -> fixed time; two values -> range; more than two
    #        values -> list of possible times
    # TODO: add some convert time function that turns seconds to frames?
    def get_time(self, stim):
        '''Get time of specific stimulus/event from the config.

        If the config specifies a single value - this value, specified in
        frames is drawn. If the time in config is a two-element list,
        a random value from that interval is drawn.

        Parameters
        ----------
        stim : str
            Name of the stimulus/event - just like in the config file.

        Returns
        -------
        time : int
            Time in frames.
        '''
        time = self.times[stim]

        # if time is a two-element list - draw random int from range
        if isinstance(time, list) and len(time) == 2:
            time = random.randint(*time)
        return time

    def check_quit(self, key=None):
        '''Exit procedure if quit key was pressed.

        Checks whether quit key, as specified in settings.yaml was pressed.
        Quits procedure if it was pressed.

        Parameters
        ----------
        key : str | list of str
            Optional list of pressed keys - if the keyboard buffer was already
            checked.
        '''
        check_quit(self, key=key)

    def set_window(self, window, frame_time=None, translate_times=None,
                   request_screen_refresh_rate=None,
                   screen_refresh_rate_acceptable_difference=2.5):
        '''Set window and check screen refresh rate.

        Parameters
        ----------
        window : psychopy.visual.Window
            Window to be set.
        frame_time : float
            Frame time in seconds. If not specified, it will be measured.
        translate_times : list of str
            List of stimuli names that should be translated from seconds to
            frames.
        request_screen_refresh_rate : float | None
            If not ``None``, the measured screen refresh rate will be compared
            to this value. If the difference is larger than the
            ``screen_refresh_rate_acceptable_difference``, an error will be
            raised.
        screen_refresh_rate_acceptable_difference : float
            Acceptable difference between measured and requested screen refresh
            rate. If the difference is larger, the user will be asked to
            confirm the screen refresh rate.
        '''
        # set window, hide mouse
        new_window = self.window is not window
        self.window = window
        def update_window(stim):
            if isinstance(stim, (list, tuple)):
                for item in stim:
                    update_window(item)
            elif hasattr(stim, 'win'):
                stim.win = window
        for stim in getattr(self, 'stim', {}).values():
            update_window(stim)
        if window.mouseVisible:
            window.mouseVisible = False

        # "please wait" info
        lang = self.settings.get('language', 'eng')
        info_text = 'Please wait...' if lang == 'eng' else 'Proszę czekać...'
        wait_text = visual.TextStim(window, text=info_text, height=0.075,
                                    units='height')
        wait_text.autoDraw = True
        window.flip()

        # check screen refresh rate
        try:
            if self.frame_time is None or frame_time is not None or new_window:
                if frame_time is None:
                    frame_time = get_frame_time(window)
                    print(f'Measured frame time is: {frame_time:0.3f}')
                if not np.isfinite(frame_time) or frame_time <= 0:
                    raise ValueError('frame_time must be finite and positive.')

                # Convert from the original seconds, including on replacement.
                if translate_times is None:
                    translate_times = ['times'] if 'times' in self.settings else []
                for field in translate_times:
                    tms = seconds_to_frames(self.settings[field], frame_time)
                    setattr(self, field, tms)
                self.frame_time = frame_time
        finally:
            wait_text.autoDraw = False

        if request_screen_refresh_rate:
            # check if screen refresh rate is acceptable
            screen_refresh_rate = 1 / self.frame_time
            difference = abs(screen_refresh_rate - request_screen_refresh_rate)

            msg = (f'Measured screen refresh rate: {screen_refresh_rate:0.2f}'
                   ' Hz\nRequested screen refresh rate: '
                   f'{request_screen_refresh_rate:0.2f} Hz')

            msg_text = visual.TextStim(window, text=msg, height=0.05,
                                       pos=(0, 0.15), units='height')
            msg_text.autoDraw = True
            window.flip()

            # show the message for a few frames
            for _ in range(20):
                window.flip()

            # show a message accepting or rejecting the screen refresh rate
            if difference > screen_refresh_rate_acceptable_difference:
                accept_screen = False
                msg = 'Screen refresh rate is different from requested'
                msg_color = 'red'
            else:
                accept_screen = True
                msg = 'OK'
                msg_color = 'green'

            msg_ifaccept = visual.TextStim(
                window, text=msg, height=0.05, pos=(0, -0.15), units='height',
                color=msg_color
            )
            msg_ifaccept.autoDraw = True
            window.flip()

            # wait for a keypress
            key = event.waitKeys()[0]
            msg_text.autoDraw = False
            msg_ifaccept.autoDraw = False

            if not accept_screen:
                raise RuntimeError('Screen refresh rate is not acceptable.')


    # TODO - better documentation of set_responses
    def set_responses(self, xid_devices=None):
        # check if Cedrus response box is available, else keyboard is used
        field = 'error_when_no_response_box'
        error_no_respbox = self.settings.get(field, False)
        field = 'use_response_device_objects'
        use_resp_objs = self.settings.get(field, False)

        recovery = self.settings if self.settings.get('recover_response_box') else None
        self.response_device, self.devices = set_up_response_box(
            xid_devices=xid_devices, error=error_no_respbox,
            recovery_settings=recovery)

        if self.response_device is None:
            # keyboard
            if error_no_respbox:
                raise RuntimeError('Could not find Cedrus response box.')
            elif use_resp_objs:
                from psychopy.hardware.keyboard import Keyboard
                self.response_device = Keyboard()
            self.response_device_type = 'keyboard'
        else:
            # response box
            if use_resp_objs:
                self.response_device = CedrusResponseBox(self.response_device)
            self.response_device_type = 'cedrus'

        # pick key mappings depending on available device
        if self.response_device_type == 'keyboard':
            self.resp_keys = list(self.settings['resp_keys'])
        else:
            # cedrus response box keys
            self.resp_keys = list(self.settings['resp_keys_box'])

        self.resp_names = list(self.settings['resp_names'])
        if len(self.resp_keys) != len(self.resp_names):
            raise ValueError('resp_keys and resp_names must have equal lengths.')
        self.resp_mapping = {key: name for name, key in
                             zip(self.resp_names, self.resp_keys)}

        # set triggers to keys, not descriptions:
        original_triggers = self.settings['triggers']
        self.triggers = {key: val for key, val in original_triggers.items()
                         if key not in self.resp_names}
        self.triggers.update({key: original_triggers[name]
                              for key, name in self.resp_mapping.items()
                              if name in original_triggers})

        # add quit button to responses
        if self.quitopt['enable']:
            quit_key = self.quitopt['button']
            if quit_key not in self.resp_keys:
                self.resp_keys.append(quit_key)
                self.resp_names.append('quit')
            self.resp_mapping[quit_key] = 'quit'
            # Resolve the default at setup time, outside the response path.
            self.triggers.setdefault(quit_key, 0)

        self.resp_inv_mapping = {name: key
                                 for key, name in self.resp_mapping.items()}

    def set_triggers(self):
        # set up trigger log and trigger device
        device = (self.settings['trigger_device']
                  if 'trigger_device' in self.settings else 'lpt')
        pulse_duration = (self.settings['trigger_pulse_duration']
                          if 'trigger_pulse_duration' in self.settings
                          else None)
        port_address = self.settings.get('port_address',
                                         self.settings.get('port_adress'))
        self.trigger_device, self.send_trigger = set_up_triggers(
            self.send_triggers, device=device, xid_devices=self.devices,
            port_address=port_address, pulse_duration=pulse_duration)

    # DISPLAY
    # -------
    # to break from a loop when in subfunction:
    # TODO: change the tests for loop break into one try-except?
    # see: https://stackoverflow.com/questions/16073396/breaking-while-loop-with-function
    def show_all_trials(self, start_from=None, stop_after=None,
                        stop_at_corr=None, n_consecutive=None,
                        min_trials=None, subject_postfix='', staircase=None,
                        staircase_param=None, staircase_full_row=False,
                        staircase_ignore_na=False, break_args=dict(),
                        post_tri_fun=None, break_every=None,
                        break_after_error=False,
                        correctness_column='ifcorrect', **args):
        """Present all trials in the experiment.

        Requires the experiment to have:
        * ``.trials`` attribute with DataFrame specifying consecutive trials to
          present.
        * ``.show_trial()`` method that takes one row from the trials
          dataframe and optional ``feedback`` argument.

        If you want a break to be shown every n trials the settings files
        needs to have:
        * ``break_every_n_trials`` informing how often a break is shown
          (every n trials).

        If ``stop_at_corr`` is used then there are additional requirements:
        * the experiment object needs to have a ``.beh`` attribute with
          a dataframe of behavioral responses.
        * ``.show_trial()`` must populate the selected correctness column.

        Parameters
        ----------
        start_from : int | None
            Start from given trial. This value refers to trial numbers in
            trial column, so it does not have to be 0-based. If ``None``
            starts from the first trial.
        stop_after : int | None
            Stop after completing given trial. This value refers to trial
            numbers in trial column, so it does not have to be 0-based. If
            ``None``- stops after the last trial.
        stop_at_corr : float | None
            If not ``None`` - stop trials presentation after some correctness
            has been attained.
        n_consecutive : int | None
            If not ``None`` and ``stop_at_corr`` is not None: how many trials
            the correctness has to be above the ``stop_at_corr`` threshold to
            finish presentation. Useful for training.
        min_trials : int | None
            Additional constraint if ``stop_at_corr`` is not None: how many
            trials the participant has to complete to allow for correctness
            based training termination.
        subject_postfix : str
            Postfix to add to the subject identifier when saving the data to
            disk. Useful for different experiment parts for example for
            training: ``subject_postfix='_train'``. Defaults to ``''`` (no
            postfix).
        staircase : psychopy Staircase | None
            Staircase to use to fit intensity of the independent variable of
            interest. This can be any object with ``.next()`` method
            (returning stimulus intensity for the next trial) and
            ``.addResponse`` method that takes correctness of the behavioral
            response as input. If you are using ``staircase`` argument, you
            need to also set the ``staircase_param`` (see below).
        staircase_param : str | None
            Column name in the ``.trials`` and ``.beh`` DataFrame of the
            experiment to change based on values returned by the staircase.
            The staircase stimulus intensity values are passed to
            ``.show_trial()`` through the ``.trials`` dataframe.
        staircase_full_row: bool
            Whether to pass entire trial row to the staircase object. Defaults
            to ``False``.
        staircase_ignore_na: bool
            Whether to ignore trials with no response in the staircase.
            Defaults to ``False``. The no response is indicated by NaN in the
            ``'RT'`` column of the ``.beh`` DataFrame.
        break_args : dict
            Additional arguments passed to ``.present_break()`` method.
            See the docs of ``.present_break()`` for more information.
        post_tri_fun : function
            Function evaluated after the trial is finished. Has to accept the
            Experiment object as the input argument.
        break_every : int | None
            How many trials should pass before the break screen is shown.
        break_after_error : bool
            If ``True``, show break after every error.
        correctness_column : str
            Name of the behavioral-data column containing response correctness.
            Defaults to ``'ifcorrect'``. For prefixed responses, pass the full
            column name explicitly, for example ``'choice_ifcorrect'``.
        """
        # TODO: perform error checks at the beginning
        if staircase is not None and staircase_param is None:
            raise ValueError('If you pass a staircase object to '
                             '`run_all_trials`, you have to also define '
                             'the `staircase_param` argument.')

        uses_correctness = (stop_at_corr is not None or break_after_error
                            or (staircase is not None
                                and not staircase_full_row))
        if uses_correctness and not isinstance(correctness_column, str):
            raise TypeError('correctness_column must be a string.')

        # set up variables for correctness checks
        disp_corr = None
        show_break = False
        trials_without_break = 0
        if stop_at_corr is not None:
            n_above = 0
            min_trials = 0 if min_trials is None else min_trials
            n_consecutive = 1 if n_consecutive is None else n_consecutive
        elapsed_trials = 0

        # find trial colum
        tri_col_orig = ['trial', 'trial_number', 'trial_index']
        tri_col = [col for col in self.trials.columns if col in tri_col_orig]
        if len(tri_col) == 0:
            col_names = ' or '.join(tri_col_orig)
            raise ValueError('The trials dataframe has to contain a trial '
                             'identifier column named {}'.format(col_names))
        else:
            self.tri_col = tri_col[0]

        # check where to start and where to stop
        def trial_position(identifier):
            positions = np.flatnonzero(self.trials[self.tri_col] == identifier)
            if len(positions) != 1:
                raise ValueError(f'Trial identifier {identifier!r} must match exactly one row.')
            return int(positions[0])

        if not self.trials.index.is_unique:
            raise ValueError('Trial dataframe index must be unique.')
        if start_from is None:
            start_trial_idx = self.current_idx + 1
        else:
            start_trial_idx = trial_position(start_from)

        stop_before_idx = len(self.trials)
        if stop_after is not None:
            stop_before_idx = trial_position(stop_after) + 1
            if stop_before_idx <= start_trial_idx:
                raise ValueError('stop_after precedes the first trial to present.')
        if start_trial_idx >= stop_before_idx:
            return
        # show consecutive trials
        t_idx = start_trial_idx
        continue_showing = True
        while continue_showing and t_idx < stop_before_idx:
            previous = (self.current_idx, self.current_trial,
                        getattr(self, 'current_loc', None))
            self.current_idx = t_idx
            self.current_loc = self.trials.index[t_idx]
            self.current_trial = self.trials.iloc[t_idx, :][self.tri_col]

            # get data from staircase
            if_continue = handle_staircase(self, staircase, staircase_param)
            if not if_continue:
                self.current_idx, self.current_trial, self.current_loc = previous
                break

            # present trial
            trial_info = self.trials.loc[self.current_loc, :]
            interrupted_pad = None
            try:
                self.show_trial(trial_info, **args)
            except ResponseBoxDisconnected as error:
                interrupted_pad = error.pad
                self._record_pad_interruption(error)
                show_break = False
            else:
                elapsed_trials += 1
            self._completed_trial_indices.append(t_idx)

            needs_current_correctness = (
                break_after_error
                or (staircase is not None and not staircase_full_row))
            if interrupted_pad is None and needs_current_correctness:
                value = self.beh.loc[self.current_loc, correctness_column]
                ifcorr = 0 if pd.isna(value) else int(value)
                if break_after_error:
                    show_break = ifcorr == 0

            # inform the staircase about the outcome
            if staircase is not None and interrupted_pad is None:
                inform_staircase = True
                if staircase_ignore_na:
                    rt = self.beh.loc[self.current_loc, 'RT']
                    if pd.isna(rt):
                        inform_staircase = False
                if inform_staircase:
                    resp = (self.beh.loc[self.current_loc, :]
                            if staircase_full_row else ifcorr)
                    staircase.addResponse(resp)

            # save data after each trial
            save_beh_data(self, postfix=subject_postfix)
            save_trigger_log(self, postfix=subject_postfix)

            # post trial function
            if interrupted_pad is not None:
                interrupted_pad.recover(self.window)
            elif post_tri_fun is not None:
                post_tri_fun(self)

            # calculate correctness if needed
            if stop_at_corr is not None and interrupted_pad is None:
                n_above, disp_corr = _check_correctness(
                    self, n_above, stop_at_corr, start_trial_idx,
                    correctness_column)
                if n_above >= n_consecutive and elapsed_trials >= min_trials:
                    break

            if stop_after is None:
                # we do it here in case trials are added on the fly
                stop_before_idx = self.trials.shape[0]

            # whether to show a break
            if not t_idx == stop_before_idx - 1:
                trials_without_break = _check_break(
                    self, trials_without_break, break_every=break_every,
                    corr=disp_corr, show_break=show_break, **break_args)

            t_idx += 1
            if t_idx >= stop_before_idx:
                continue_showing = False

    def show_trial(self, trial, feedback=False):
        '''Present a single trial.

        You need to overwrite this method in you Experiment subclass.
        '''
        pass

    def _record_pad_interruption(self, error):
        row = self.current_loc
        self.beh.loc[row, 'time_end'] = self.exp_clock.getTime()
        self.beh.loc[row, 'device_interrupted'] = True
        self.beh.loc[row, 'response_box_error'] = str(error)
        self.beh.loc[row, ['key', 'resp', 'ifcorrect', 'RT']] = np.nan
        if 'device_interrupted' in self.triggers:
            # Leave a gap after a probe pulse that just started on this flip.
            if self.send_triggers and self.settings.get('trigger_device') == 'cpod':
                pulse_ms = self.settings.get('trigger_pulse_duration')
                if pulse_ms is None:
                    pulse_ms = DEFAULT_CPOD_PULSE_MS
                core.wait((pulse_ms + 5) / 1000)
            self.send_trigger(self, self.triggers['device_interrupted'])

    def present_break(self, img=None, text=None, corr=None, corr_pos=None,
                      text_params=dict()):
        '''Start a break that is controlled by the subject.

        Parameters
        ----------
        img : psychopy.visual.ImageStim | None
            Image that should be presented on the screen during break.
        text : str | None
            Text that should be presented on the screen during break.
        corr : tuple | None
            If not ``None`` then has to be tuple of ``(n_trials, n_correct)``
            format. The correctness will be displayed in the lower section
            of the screen.
        corr_pos : tuple | None
            Position of the correctness text (in relevant window units).
        text_params : dict
            Additional parameters passed to ``psychopy.visual.TextStim``.
        '''
        # prepare break trigger
        if 'break' in self.triggers:
            set_trigger(self, 'break')

        # show image
        stimuli = []
        if img is not None:
            stimuli.extend(img if isinstance(img, list) else [img])

        # additional text
        texts = text if isinstance(text, list) else [text]
        for text in texts:
            if isinstance(text, str):
                # TODO: make text positioning smarter?
                # TODO: if multiple text strings, put them one below the other
                y_pos = -2.5 if img is not None else 0
                params = dict(pos=(0, y_pos), color=(-1, -1, -1), wrapWidth=30)
                params.update(text_params)
                text = visual.TextStim(self.window, text=text, **params)
                stimuli.append(text)
            elif isinstance(text, visual.TextStim):
                stimuli.append(text)

        if corr is not None:
            lang = 'pl'
            if 'language' in self.settings:
                lang = self.settings['language']

            if lang == 'pl':
                template = '{} / {} poprawnych wyborów ({:.1f}%)'
            elif lang == 'eng':
                template = '{} / {} correct choices ({:.1f}%)'

            if corr_pos is None:
                corr_pos = (0, -5)

            correctness = corr[1] / corr[0] * 100
            text = template.format(corr[1], corr[0], correctness)
            text = visual.TextStim(self.window, text=text, pos=corr_pos,
                                   color=(-1, -1, -1))
            text.wrapWidth = 30
            stimuli.append(text)

        k = wait_on_screen(self.window, self.response_device, stimuli, wait_keys=waitKeys)
        self.check_quit(key=k)

        if 'after_break' in self.times:
            self.show_element('', self.get_time('after_break'))
        elif 'after_response' in self.times:
            self.show_element('', self.get_time('after_response'))

    # TODO - throw warning when elem is a str of len > 0 and is not present in
    #        self.stim dictionary.
    def show_element(self, elem, time=None, trigger=None, reset_clock=False,
                     await_response=False, trigger_off_time=None):
        '''Show stimuli for given time (in frames).

        Parameters
        ----------
        elem : str | list of str | psychopy object | list of psychopy objects
            Elements to simultaneously present. If the element is a string or
            list of strings, the strings refer to the ``Experiment.stim``
            dictionary. Nested input lists are not supported. A named entry may
            contain a flat list of objects, as used for fixation crosses.
        time : int | np.inf | None
            Number of frames to show the stimuli for. If np.inf then the time
            is indefinite - until subject response (only when `await_response`
            is True). If ``None`` the time is drawn from the settings.
        trigger : int | str | bool | None
            Trigger value to show or string used to check the trigger value in
            the experiment settings. If ``False`` the trigger is not sent even
            if there is a stimulus-trigger mapping in the settings file.
        reset_clock : bool | psychopy.core.Clock
            Stimulus timing clock that should be reset at stimulus presentation
            at refresh time.
        await_response : bool
            Whether to gather responses when showing stimuli and stop
            presentation once response is made.
        trigger_off_time : int | None
            Time in frames after which the trigger will be turned off.
        '''
        if not isinstance(elem, (list, tuple)):
            elem = [elem]
        first = elem[0] if elem else ''
        n_frames = self.get_time(first) if time is None else time
        if (np.isnan(n_frames) or n_frames < 0
                or (np.isfinite(n_frames) and n_frames != int(n_frames))):
            raise ValueError('Presentation time must be a nonnegative frame count or infinity.')
        if n_frames == np.inf and not await_response:
            raise RuntimeError('If `time` is indefinite (`np.inf`) then '
                               '`await_response` should be True.')
        if n_frames == 0:
            return (None, np.nan) if await_response else None

        stimuli = resolve_stimuli(elem, self.stim)

        # prepare clock reset (psychopy or Cedrus response box)
        if isinstance(reset_clock, bool):
            if reset_clock:
                clock = get_device_clock(self)
            else:
                clock = False
        else:
            clock = reset_clock

        # set trigger
        trigger_is_false = (isinstance(trigger, bool) and not trigger)
        trigger_none_or_in_settings = (
            trigger is not None or (isinstance(first, str) and first in self.triggers))
        send_this_trigger = (trigger_none_or_in_settings
                             and not trigger_is_false)
        if send_this_trigger:
            trigger = trigger if trigger is not None else first
            clock_to_reset = None if clock is False else clock
            set_trigger(self, trigger, clock=clock_to_reset)
        elif clock is not False and clock is not None:
            self.window.callOnFlip(reset_response_clock, clock)

        if trigger_off_time is not None and trigger_off_time >= n_frames:
            # CONSIDER - show warning, error?
            # trigger_off_time = min(time - )
            trigger_off_time = None

        # frames loop
        # -----------
        frame_idx = 0
        total_time = 0.
        # we subtract half a frame so that when frame counting is not reliable
        # stimuli presentation time is not biased
        requested_time = n_frames * self.frame_time - self.frame_time * 0.5

        while (frame_idx < n_frames) and (total_time < requested_time):
            # for LPT devices - reset trigger after a number of frames
            if trigger_off_time is not None:
                if frame_idx == trigger_off_time:
                    set_trigger(self, 0)

            # draw elements and flip the window
            for stimulus in stimuli:
                stimulus.draw()
            self.window.flip()

            if frame_idx == 0:
                onset_time = self.clock.getTime()

            # check for responses if await_response
            if await_response:
                out = getKeys(
                    self.response_device, keyList=self.resp_keys,
                    timeStamped=clock, only_first=True)
                if not (isinstance(out, list) and len(out) == 0):
                    return out

            # move to the next frame
            frame_idx += 1

            # update total time
            total_time = self.clock.getTime() - onset_time

        if await_response:
            # no response given in time, return empty info
            return None, np.nan

    # TODO: mark send_triggers text or value in RED if ``False``
    # TODO: consider adding session field (saved in filename)
    def get_subject_info(self, window_size=(800, 600), age=True, gender=True,
                         additional=None):
        '''Open gui to gather information about the subject.'''
        rand_val = np.random.randint(1000)
        subj_initial = f'test_{rand_val:03d}'

        subject = {}
        fields = []
        myDlg = gui.Dlg(title="Subject Info", size=window_size)

        def add_field(name, destination, label=None, **kwargs):
            myDlg.addField(name if label is None else label, **kwargs)
            fields.append((destination, name))

        myDlg.addText('Participant information')
        add_field('id', subject, label='ID', initial=subj_initial)

        if age:
            add_field('age', subject)

        if gender:
            choices = (['female', 'male'] if isinstance(gender, bool)
                       else gender)
            add_field('gender', subject, choices=choices)

        if additional is None:
            additional = {'skip training': False,
                          'send_triggers': self.send_triggers}
        elif isinstance(additional, bool) and not additional:
            additional = {'send_triggers': self.send_triggers}
        else:
            additional = dict(additional)
            additional.setdefault('send_triggers', self.send_triggers)

        if additional:
            myDlg.addText('Experiment setup')
            for fld, init in additional.items():
                if isinstance(init, list):
                    add_field(fld, self.settings, choices=init)
                else:
                    add_field(fld, self.settings, initial=init)

        myDlg.show()  # show dialog and wait for OK or Cancel

        if myDlg.OK:  # Ok was pressed
            # Both older lists and newer PsychoPy IndexDicts support indexing.
            for idx, (destination, name) in enumerate(fields):
                destination[name] = myDlg.data[idx]
            self.subject = subject
            self._session_files = SessionFiles(self.data_dir, subject['id'], base_dir=self.base_dir)
            previous_send_triggers = self.send_triggers
            self.send_triggers = self.settings['send_triggers']
            if self.send_triggers != previous_send_triggers and hasattr(self, 'send_trigger'):
                self.set_triggers()
        else:
            core.quit()


def _check_break(exp, trials_without_break, break_every=None, show_break=False,
                 **args):
    '''Check whether to show the break.'''

    if break_every is None and 'break_every_n_trials' in exp.settings:
        break_every = exp.settings['break_every_n_trials']

    if break_every is not None and not show_break:
        trials_without_break += 1
        show_break = (break_every > 0
                      and trials_without_break >= break_every)
    if show_break:
        trials_without_break = 0
        exp.present_break(**args)
    return trials_without_break


def _check_correctness(exp, n_above, stop_at_corr, start_idx,
                       correctness_column):
    rows = exp.beh.iloc[start_idx:exp.current_idx + 1]
    if 'device_interrupted' in rows:
        rows = rows.loc[~rows.device_interrupted]
    corr = rows[correctness_column]
    n_resp, n_corr = corr.shape[0], (corr == True).sum()
    disp_corr = (n_resp, n_corr)

    # check if correctness conditions are fulfilled
    correctness = n_corr / n_resp
    n_above = n_above + 1 if correctness >= stop_at_corr else 0
    return n_above, disp_corr
# time
# ----
def get_frame_time(win, frames=25):
    # ``set_window`` already displays its localized "Please wait" text.
    args = dict(nIdentical=frames, nMaxFrames=frames * 10)
    # Newer PsychoPy versions display an additional frame-rate message. Hide
    # it when supported, while retaining compatibility with older signatures.
    method = win.getActualFrameRate
    if 'infoMsg' in inspect.signature(method).parameters:
        args['infoMsg'] = ''
    frame_rate = method(**args)
    if frame_rate is None:
        # try one more time
        frame_rate = method(**args)
    if frame_rate is None or not np.isfinite(frame_rate) or frame_rate <= 0:
        raise RuntimeError('Could not measure a stable screen refresh rate; '
                           'supply frame_time explicitly or check the display.')
    return 1.0 / frame_rate


def seconds_to_frames(time_in_seconds, frame_time):
    """Convert durations to frames, warning and using one if rounding gives zero."""
    assert isinstance(time_in_seconds, dict)
    if not np.isfinite(frame_time) or frame_time <= 0:
        raise ValueError('frame_time must be finite and positive.')
    time_in_frames = dict()
    def to_frames(value, key):
        value = float(value)
        if np.isnan(value) or value < 0:
            raise ValueError('Durations must be nonnegative.')
        n_frames = np.inf if np.isinf(value) else int(round(value / frame_time))
        if n_frames == 0:
            warnings.warn(
                f'Duration {key!r} ({value:g} seconds) rounds to 0 frames '
                f'at frame_time={frame_time:g} seconds; using 1 frame instead.',
                UserWarning, stacklevel=3)
            n_frames = 1
        return n_frames
    for key, val in time_in_seconds.items():
        if isinstance(val, str) and val == 'inf':
            time_in_frames[key] = np.inf
        elif isinstance(val, list):
            time_in_frames[key] = [to_frames(value, key) for value in val]
        else:
            time_in_frames[key] = to_frames(val, key)
    return time_in_frames


def read_settings(exp, config_file):
    exp.settings = load_settings(config_file)

    exp.send_triggers = exp.settings['send_triggers']
    exp.triggers = exp.settings['triggers'].copy()

    if 'times' in exp.settings:
        exp.times = exp.settings['times']

    # key mappings
    exp.quitopt = exp.settings['quit']


# TODO: make universal
def prepare_instructions(exp, subdir=None, postfix=None, prefix=None):
    '''Find instruction images specific to participants gender.'''
    # check language and gender:
    if prefix is None:
        prefix = ['Slide', 'Slajd']
    else:
        if not isinstance(prefix, list):
            prefix = [prefix]

    image_exts = ['.png', '.jpg', '.jpeg', '.bmp']

    if 'language' in exp.settings:
        lang = exp.settings['language']
    else:
        lang = 'eng'

    resp_subdir = ('keyboard' if exp.response_device_type == 'keyboard'
                   else 'response_box')
    if postfix is not None:
        resp_subdir += postfix
    instr_dir = exp.base_dir / 'instr' / lang / resp_subdir
    if subdir is not None:
        instr_dir = instr_dir / subdir
    all_files = os.listdir(instr_dir)
    all_files.sort()  # sort the file names, just to be safe

    def good_img(fname, has_not=None):
        is_good = any(x in fname for x in prefix)
        is_good = is_good and any(
            fname.lower().endswith(ext) for ext in image_exts)

        if has_not is not None:
            is_good = is_good and has_not not in fname
        return is_good

    if lang == 'pl':
        # for polish it should be ['płeć'], but we use ['gender']
        is_fem = exp.subject['gender'] in ['kobieta', 'female']
        has_not = 'mal' if is_fem else 'fem'
    else:
        has_not = None

    instr = [op.join(instr_dir, fname) for fname in all_files
             if good_img(fname, has_not=has_not)]
    return instr


# TODO - make it be a little smarter
def prepare_navigation(exp):
    '''
    Prepare navigation for instructions.

    Left and right keys are mapped to previous and next instructions actions.
    '''
    navig = dict()
    if 'left' in exp.resp_names and 'right' in exp.resp_names:
        for key, direction in zip(['left', 'right'], ['prev', 'next']):
            navig[exp.resp_inv_mapping[key]] = direction
    else:
        for key, direction in zip(exp.resp_names[:2], ['prev', 'next']):
            navig[exp.resp_inv_mapping[key]] = direction
    return navig


# TODO: could only return the value and fill the df's
#       and the error would be caught outside (try-except)
#       or a different, more specific error would be raised here
def handle_staircase(exp, staircase, staircase_param):
    if staircase is not None:
        try:
            value = staircase.next()
        except StopIteration:  # we got a StopIteration error
            return False
        exp.trials.loc[exp.current_loc, staircase_param] = value
        exp.beh.loc[exp.current_loc, staircase_param] = value
    return True


def generate_intensity_steps_from_questplus_weibull(
    staircase, corr=None, return_curve=False, modify_threshold=None):
    '''Create intensity steps from finished quest plus object.

    Requires ``questplus`` package (available in standard PsychoPy
    distribution).

    Parameters
    ----------
    staircase : psychopy.data.QuestPlusHandler
        Psychopy quest plus object to use.
    corr : list-like | None
        The returned stimulus intensity values will correspond to these
        correctness (hit rate) steps in the weibull model fit by the
        quest plus procedure.
    return_curve : bool
        If True, return the weibull curve as well as a dictionary with x and y
        keys.
    modify_threshold : None | float
        If not None, the threshold will be multiplied by this value. The goal
        of this parameter is to proactively counteract changes in participant
        performance that result from learning. Useful mostly when the number
        of trials for fitting psychometric function is low - moderate (below
        80 trials, lets say).
    scale : str | None
        Can be: ``'linear'``, FIX...

    Returns
    -------
    intensity : numpy.ndarray
        Numpy vector with intensity values corresponding to the required
        correctness steps.
    '''
    from questplus.psychometric_function import weibull

    corr = [0.55, 0.65, 0.75, 0.85, 0.95] if corr is None else corr

    params = staircase.paramEstimate
    keys = ['threshold', 'slope', 'lapseRate']
    thresh, slope, lapse = [params[key] for key in keys]

    if modify_threshold is not None:
        thresh *= modify_threshold

    intensity_domain = np.linspace(0.000001, 1, num=10_000)
    prop_corr = weibull(intensity=intensity_domain, threshold=thresh,
                        slope=slope, lower_asymptote=0.5, lapse_rate=lapse,
                        scale='linear')
    prop_corr = np.squeeze(prop_corr.values)

    idxs = [np.abs(prop_corr - x).argmin() for x in corr]
    intensity = intensity_domain[idxs]

    if return_curve:
        return intensity, {'x': intensity_domain, 'y': prop_corr}
    else:
        return intensity
