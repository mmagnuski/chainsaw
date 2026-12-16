"""Small real-PsychoPy rendering check; run explicitly, outside pytest.

Opens a window, uses synthetic keyboard responses, disables hardware triggers,
and saves test output only to the requested directory. Example:

python tests/smoke_switchorder.py --output-dir /tmp/switchorder-smoke
"""
import argparse
import json
import sys
from pathlib import Path
from types import ModuleType

import pandas as pd
import psychopy
from psychopy import event, visual

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from chainsaw import exp_utils


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--experiment', type=Path,
                        default=Path(__file__).resolve().parents[2] / 'exp_switchorder')
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    path = args.experiment / 'exp.py'
    module = ModuleType('switchorder_smoke_exp')
    module.__file__ = str(path)
    exec(compile(path.read_text(encoding='utf-8'), str(path), 'exec'), module.__dict__)

    original_load = exp_utils.load_settings
    def smoke_settings(path):
        settings = original_load(path)
        settings['send_triggers'] = False
        settings['error_when_no_response_box'] = False
        return settings

    exp_utils.load_settings = smoke_settings
    try:
        exp = module.ManipordExperiment(args.experiment)
    finally:
        exp_utils.load_settings = original_load
    # Do not use a connected response device during this synthetic-response test.
    exp.set_responses(xid_devices=[])
    exp.data_dir = args.output_dir
    exp.subject = {'id': 'smoke', 'gender': 'female'}
    exp.settings.update(language='eng', colorblind=False)

    original_get_keys = event.getKeys
    def synthetic_keys(keyList=None, timeStamped=False, **kwargs):
        if not keyList or keyList == ['escape']:
            return []
        elapsed = timeStamped.getTime() if timeStamped else 0
        if elapsed >= 0.05:
            row = exp.trials.iloc[exp.current_idx]
            key = 'j' if row.correct_response == 'right' else 'f'
            return [(key, elapsed)]
        return []

    window = visual.Window(size=(800, 600), fullscr=False, units='height',
                           checkTiming=False, autoLog=False, winType='pyglet')
    try:
        # PsychoPy 2022 initializes its viewport on the first flip when the
        # usual startup timing measurement is disabled for a short smoke test.
        window.flip()
        exp.set_window(window, frame_time=1 / 60)
        exp.create_stimuli()
        # The historical radius=0.2 call must keep its physical radius of 0.1.
        assert exp.stim['feedback_correct'].radius == 0.1
        # Speed up the visual smoke check without modifying experiment settings.
        exp.times = {key: 3 for key in exp.times}
        event.getKeys = synthetic_keys
        results = {}
        for kind in ('training_01', 'training_02', 'main_l3'):
            exp.create_trials(kind=kind)
            trial_column = 'trial_number' if kind == 'training_01' else 'trial'
            exp.show_all_trials(stop_after=exp.trials[trial_column].iloc[0],
                                subject_postfix='_' + kind,
                                feedback=True, simple=kind == 'training_01')
            saved = pd.read_csv(args.output_dir / f'{exp.session_files.stem}_{kind}.csv')
            assert len(saved) == 1 and saved.ifcorrect.all()
            assert saved.RT.gt(0).all()
            results[kind] = {'rows': len(saved), 'RT': float(saved.RT.iloc[0])}
        exp.stim['img0'].draw()
        exp.stim['feedback_correct'].draw()
        window.getMovieFrame(buffer='back')
        window.saveMovieFrames(str(args.output_dir / 'render.png'))
        print(json.dumps({'psychopy': psychopy.__version__, 'pandas': pd.__version__,
                           'trials': results, 'output_dir': str(args.output_dir)}))
    finally:
        event.getKeys = original_get_keys
        window.close()


if __name__ == '__main__':
    main()
