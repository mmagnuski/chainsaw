# chainsaw
*Cause every psycho(py) needs a chainsaw*  
  
Set of tools for PsychoPy. Contains an experiment class that easies things up and a bunch of useful functions.

Some of the things that `chainsaw` helps with:
* reading settings from `settings.yaml` file
* showing instructions built from images or text files, where some of the pages are python functions (allows to show actual trial examples as part of the instructions) 
* showing breaks every n trials
* function to show a forced break - that has to last at least N seconds - with a nice timer.
* presenting stimuli with simple commands. For example `exp.show_element('fix', trigger=100)` (where `exp` is an instance of the `Experiment` class) automatically checks stimuli dictionary for `'fix'` key (exp.stim dictionary created by the user at the experiment start), draws time for `'fix'` defined in the `settings.yaml` (converting the time to number of frames) and fires a trigger synced with screen refresh using the device defined in `settings.yaml` (LPT port or CPOD Cedrus device). 
* training that continues conditional on participant correctness
* fitting stimuli intensity with a staircase or the quest plus method
* sending triggers through LPT or C-pod device
* simple interface to gather responses from Cedrus response box (`getKeys` and `waitKeys` just like when using keyboard in psychopy)
* `CedrusResponseBox` object that mimics `psychopy.hardware.keyboard.Keyboard` and returns set of psychopy keys objects.
* saving triggers to a `.log` file (helps testing triggers without LPT port, Cedrus C-POD or in general without the recording device)

Chainsaw reserves a session basename such as `s01_20260501_1345` in the
experiment's data directory. A second run with the same ID in that minute
gets `_02`, then `_03`. Phase CSVs and trigger logs share the session basename.
The base CSV is reserved even for experiments that write only phase files.
After subject setup, `exp.session_files.stem` gives the basename.

The two core elements of experiment built with `chainsaw` are the experiment object (subclassed from `chainsaw.exp_utils.Experiment`) and the `settings.yaml` file.  
🚧 more description and examples will arrive later 🚧

## Cedrus button layout

One of our eight-button RB-844 pads reports itself as an RB-540. By default,
Chainsaw uses the RB-844 layout for a pad reporting RB-540. This keeps the
large bottom-left and bottom-right buttons at codes `2` and `3`. The mapping
is applied in memory during device setup and survives reconnection.

For a genuine five-button RB-540, set `rb540_as_rb844: false` in the
experiment's YAML file. Other models keep their normal pyxid2 mappings.

## Save trigger logs by phase

Chainsaw sends the marker, resets the response timer if requested, then
reads the timestamp for the software log and keeps the entry in memory.
`show_all_trials()` appends new rows to the log at the end of each trial.
`reset_beh()` leaves the trigger history and the last saved position alone.

Pass the phase suffix directly to `show_all_trials()`. If you send a marker
after the last trial, call `save_trigger_log()` with the same suffix to
append it. For example, Switchorder's `show_thank_you()` sends a marker
when the final screen appears.

```python
from chainsaw.io_utils import save_trigger_log

exp.show_all_trials(subject_postfix='_main_II')
show_thank_you(exp)
save_trigger_log(exp, postfix='_main_II')
```

## Archive the images used in a session

Pass the stimulus paths in image-ID order. Relative paths start at the experiment directory. The session folder uses the original filenames, so choose distinct filenames for different images.

```python
images = [exp.base_dir / 'img' / name for name in ('face.png', 'house.png')]
stamp, session_dir, filenames = exp.session_files.archive_images(images)
first_image = images[0]
```

Call this once after participant setup. Load the stimuli from the original
paths in `images`. The backup is in `session_dir`.
Chainsaw uses the same session name for data and images. Pass just the phase
suffix, such as `subject_postfix='_main_I'`, to `show_all_trials()`.
Each `img-previous/<participant>_<stamp>/` contains the images and an `images.csv` mapping image IDs to filenames and SHA-256 checksums. Copy that folder on its own to export the session images. When the drive supports hard links, identical files share storage with `img-previous/_objects/`. Other drives use ordinary copies. Edit the source images when preparing new stimuli.

The [bug review](BUG_REVIEW.md) documents corrected failures and compatibility
changes. Headless regression tests require NumPy, pandas, PyYAML, and pytest:

```sh
python -m pytest -q
```

The tests use simulated PsychoPy interfaces and require no display or response
hardware. Verify actual refresh timing and trigger/response devices on the
experiment computer before collecting data.

The [exp_switchorder compatibility report](SWITCHORDER_COMPATIBILITY.md) covers
the dependent experiment's training/main phases and the `~/envs/psychopy` pixi
environment used to check them.
