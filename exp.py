# -*- encoding: utf-8 -*-
from pathlib import Path
import numpy as np
from .exp_utils import Experiment as _Experiment, get_frame_time, seconds_to_frames


# Experiment properties:
# window       - psychopy window
# clock        - psychopy clock used for timing responses
# exp_clock    - psychopy clock used for timing the whole experiment
# settings - read from a yaml file, see settings.yaml and settings.md
# stim     - dictionary str -> psychopy object containing all the stimuli used
#            in the experiment
# triggers - dictionary mapping between stimuli names and trigger values
#
# subject  - dictionary containing subject info, has to contain 'id' key
#            containing a string with subject identifier
#

# more about settings
# port_adress?
# quitopt?
#

# consider:
# start exp without a window
# change how subject and port stuff is held in Experiment

# resp_keys and resp_mapping
# classical setup is True / False
# but could be for example: ['triangle', 'square', 'circle']
# there should be a method for that - so one could override

class Experiment(_Experiment):
    '''Compatibility entry point for the experiment implementation in exp_utils.'''

    def __init__(self, base_dir=None, frame_time=None):

        super().__init__(Path.cwd() if base_dir is None else Path(base_dir))
        self._initial_frame_time = frame_time


    def set_window(self, window, frame_time=None, **kwargs):
        frame_time = self._initial_frame_time if frame_time is None else frame_time
        return super().set_window(window, frame_time=frame_time, **kwargs)

    def save_data(self):
        '''Save the legacy df attribute (or beh) as CSV in the experiment directory.'''
        data = self.df if hasattr(self, 'df') else self.beh
        self.session_files.save_snapshot(data)





# time
# ----
def s2frames(time_in_seconds, frame_time):
    return seconds_to_frames(time_in_seconds, frame_time)


# utils
# -----
# - [ ] add numpy NaN or use pd.isnull...
def isnull(x):
    if x is None:
        return True
    elif isinstance(x, (list, np.ndarray)):
        return len(x) == 0
    else:
        return False
