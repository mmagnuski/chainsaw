import numpy as np
import pandas as pd
from numbers import Integral


def repeat_dataframe(df, n_reps):
    '''
    Repeat a dataframe ``n_reps`` times.

    Parameters
    ----------
    df : pandas.DataFrame
        Dataframe to repeat.
    n_reps : int
        Number of times to repeat the dataframe.

    Return
    ------
    df_rep : pandas.DataFrame
        Repeated dataframe (copy of the original dataframe).
    '''

    if not isinstance(n_reps, Integral) or n_reps < 0:
        raise ValueError('n_reps must be a nonnegative integer.')
    if n_reps == 0:
        return df.iloc[:0].copy().reset_index(drop=True)
    return pd.concat([df] * n_reps, ignore_index=True)


def shuffle(vec, block_size=None):
    '''
    Return indices to shuffle an array or dataframe in blocks.

    Parameters
    ----------
    vec : numpy array | pandas DataFrame
        Object to return shuffling indices for.
    block_size : int
        Size of each block that the object shuffling is done within.

    Returns
    -------
    indices : numpy array
        Array of shuffling indices.
    '''
    from numpy import random

    if isinstance(vec, pd.DataFrame):
        indices = np.array(vec.index.copy())
    else:
        indices = np.arange(len(vec))

    if block_size is not None and (not isinstance(block_size, Integral)
                                   or block_size <= 0):
        raise ValueError('block_size must be a positive integer.')
    if len(indices) == 0:
        return indices
    if block_size is None:
        block_size = len(indices)

    n_ind = len(indices)
    n_blocks = n_ind // block_size

    # shuffle each pack
    for start_idx in range(0, n_blocks * block_size, block_size):
        slc = slice(start_idx, start_idx + block_size)
        random.shuffle(indices[slc])

    # shuffle remaining unequal pack if present
    if n_ind > (n_blocks * block_size):
        slc = slice(n_blocks * block_size, n_ind)
        random.shuffle(indices[slc])

    return indices


def shuffle_dataframe(df, block_size=None):
    '''
    Shuffle dataframe in blocks.

    Parameters
    ----------
    df : pandas DataFrame
        The dataframe to shuffle.
    block_size : int
        Size of each block that the shuffling is done within.

    Returns
    -------
    df : pandas DataFrame
        The shuffled dataframe.
    '''
    ind = shuffle(np.arange(len(df)), block_size=block_size)
    df = df.iloc[ind, :].reset_index(drop=True)
    return df


def balance_draw(shown, load=4, each_appears=None):
    '''Draw indices balancing their presentation frequency.

    Parameters
    ----------
    shown : list
        List of integers, where each integer informs how many times given index
        has been presented. For example ``[1, 3]`` means that the first index
        has been presented one time and the second index - three times.
        Beware that ``show`` will be modified in-place.
    load : int
        How many indices are shown in one trial. Defaults to 4.
    each_appears : list | None
        If one of the selected indices will be presented more than once you
        can pass this information in this argument. For example setting
        ``each_appears=[1, 2]`` means that the first selected index will be
        presented one time, and the second one - two times.

    Returns
    -------
    selected_idx : list
        List of selected indices.
        ...
    '''
    n_images = len(shown)
    if each_appears is None:
        if not isinstance(load, Integral) or load < 0:
            raise ValueError('load must be a nonnegative integer.')
        each_appears = np.ones(load, dtype='int')
    if len(each_appears) > n_images:
        raise ValueError('Cannot draw more distinct images than are available.')

    selected_idx = list()
    used_img = np.zeros(n_images, dtype='bool')

    for add in each_appears:
        # select eligible indices
        n_shown = np.asarray(shown)
        eligible = np.flatnonzero(~used_img)
        min_shown = n_shown[eligible].min()
        indices = eligible[n_shown[eligible] == min_shown]
        np.random.shuffle(indices)
        sel_idx = indices[0]
        shown[sel_idx] += add
        used_img[sel_idx] = True
        selected_idx.append(sel_idx)
    return selected_idx


def balance_image_position(pos_per_img, max_n=1000):
    '''Draw positions for all images balancing each position per image.

    Parameters
    ----------
    pos_per_img : list
        List of lists, where each of these sub-lists indicates how many times
        given image was shown on n-th position. So ``pos_per_img[1][2]``
        informs how many times second image (index 1) was present on third
        position (index 2) in the sequence.

    Returns
    -------
    pos_to_img : numpy.ndarray
        1d array of image indices. Subsequent elements correspond
        to subsequent positions.
    '''
    n_img = len(pos_per_img)
    if n_img == 0:
        return []
    load = len(pos_per_img[0])
    if load > n_img:
        raise ValueError('Each position requires a distinct image.')
    if any(len(row) != load for row in pos_per_img):
        raise ValueError('All images must have the same number of positions.')
    pos_to_img = list()

    for pos_idx in range(load):
        # find images least shown on this position
        eligible = [ix for ix in range(n_img) if ix not in pos_to_img]
        img_n_shown = np.array([pos_per_img[ix][pos_idx] for ix in eligible])
        candidates = np.flatnonzero(img_n_shown == img_n_shown.min())
        img_idx = eligible[np.random.choice(candidates)]

        pos_per_img[img_idx][pos_idx] += 1
        pos_to_img.append(img_idx)

    return pos_to_img


def generate_orientations(num, min_ori_diff=15, ignore_cardinal=False,
                          full_circle=True, to_radians=False):
    '''Generate a sequence of random orientations.

    Allows to set minimum orientation difference or ignore angles close to
    cardinal directions (which are easier for human participants).

    Parameters
    ----------
    num : int
        Number of orientations.
    min_ori_diff : int
        Minimal orientation difference.
    ignore_cardinal : bool | int
        Cardinal-orientation exclusion width. If ``True``, orientations
        within 5 degrees (inclusive) of a cardinal orientation are excluded;
        if ``False``, they are not excluded. An integer specifies a custom
        exclusion width in degrees.
    full_circle : bool
        If ``True``, generate orientations from -180 to 179 degrees. If
        ``False``, generate orientations from -90 to 89 degrees.
    to_radians : bool
        If ``True``, return orientations in radians instead of degrees.

    Returns
    -------
    oris : numpy.ndarray
        Array of orientations.
    if_success : bool
        Whether it was possible to generate all orientations while fulfilling
        the minimum orientation difference constraint.
    '''
    if isinstance(ignore_cardinal, (bool, np.bool_)):
        ignore_cardinal = 5 if ignore_cardinal else 0
    elif not isinstance(ignore_cardinal, Integral):
        raise TypeError('ignore_cardinal must be a boolean or integer.')
    elif ignore_cardinal < 0:
        raise ValueError('ignore_cardinal must be nonnegative.')

    oris = list()
    orientation_period = 360 if full_circle else 180
    ori_val = np.arange(orientation_period) - orientation_period // 2
    ori_use = np.ones(orientation_period, dtype=bool)

    if ignore_cardinal > 0:
        distance_to_cardinal = np.abs((ori_val + 45) % 90 - 45)
        ori_use &= distance_to_cardinal > ignore_cardinal

    # first one anyway
    while (len(oris) < num):
        good_ori = ori_val[ori_use]
        if len(good_ori) == 0:
            break

        # pick one and add to oris
        chosen_ori = np.random.choice(good_ori)
        oris.append(chosen_ori)

        # remove orientations surrounding the chosen one
        distance = np.abs(ori_val - chosen_ori)
        distance = np.minimum(distance, orientation_period - distance)
        ori_use &= (distance >= min_ori_diff) & (distance > 0)

    if_success = len(oris) == num
    oris = np.array(oris)
    return (np.deg2rad(oris) if to_radians else oris), if_success


def rotate_stim_index(trials, stim_columns):
    '''Rotate stimulus indices in a dataframe.

    The rotation is a process where stimulus indices are shifted (with
    wrap-around) by a random number. For example stimulus indices ``[0, 1, 2]``
    can be rotated by 1 to get ``[1, 2, 0]``. This way every stimulus index
    `0` will be changed to `1` (and `1` to `2` and `2` to `0`) in every column
    listed in ``stim_columns``.
    The stimulus indices are assumed to be in the range ``[0, n_stim)`` where
    ``n_stim`` is the number of stimuli.
    The rotation is done in-place.

    Parameters
    ----------
    trials : pandas.DataFrame
        Dataframe with trial information and columns with stimulus indices.
    stim_columns : list
        List of columns to rotate.

    Returns
    -------
    trials : pandas.DataFrame
        Rotated dataframe.
    shift : int
        Chosen shift value.
    '''
    import random

    values = trials.loc[:, stim_columns].to_numpy().ravel()
    values = values[pd.notna(values)]
    stim_indices = np.unique(values[values >= 0])
    n_img = len(stim_indices)
    if n_img == 0:
        return trials, 0

    # choose random shift
    shift = random.choice([ix for ix in range(n_img)])
    if shift > 0:
        new_stim_indices = np.concatenate(
            [stim_indices[shift:], stim_indices[:shift]])

        mapping = dict(zip(stim_indices, new_stim_indices))
        for col in stim_columns:
            msk = trials[col].isin(stim_indices)
            trials.loc[msk, col] = trials.loc[msk, col].map(mapping)

    return trials, shift


def rotate_conditions(trials, condition_column, within=None):
    '''Reorder trials in the dataframe so that conditions are rotated/shifted.

    Condition order AACBCB can be rotated to BBACAC or CCBABA.
    Because complete rows are moved, conditions must have equal counts in the
    selected trials; otherwise a ValueError is raised before any change.

    Parameters
    ----------
    trials : pandas.DataFrame
        Dataframe with trial information and columns with condition names.
    condition_column : str
        Name of the column with condition names.
    within : str
        Query to select trials within which to rotate conditions.

    Returns
    -------
    trials : pandas.DataFrame
        Dataframe with shifted conditions.
    '''
    import random
    selected = trials.reset_index(drop=True)
    if within is not None:
        selected = selected.query(within)
    conditions = np.unique(selected.loc[:, condition_column].dropna())
    n_conditions = len(conditions)
    if n_conditions == 0:
        return trials.copy(), 0
    indices = [selected.index[selected[condition_column] == condition]
               for condition in conditions]
    if len({len(index) for index in indices}) > 1:
        raise ValueError('Rotating complete trial rows requires equal condition counts '
                         'within the selected trials.')
    cond_indices = np.arange(n_conditions, dtype='int')

    shift = random.choice([ix for ix in range(n_conditions)])

    trial_labels = np.arange(1, trials.shape[0] + 1, dtype='int')
    do_trial_renum = ('trial' in trials.columns
                      and (trials.trial == trial_labels).all())

    if shift > 0:
        cond_indices_shifted = np.concatenate(
            [cond_indices[shift:], cond_indices[:shift]])

        new_trials = trials.copy()
        for orig_ix, new_ix in enumerate(cond_indices_shifted):
            new_trials.iloc[indices[new_ix],
                             :] = trials.iloc[indices[orig_ix], :].values

        # re-numerate trials
        new_trials = new_trials.reset_index(drop=True)
        if do_trial_renum:
            new_trials.loc[:, 'trial'] = trial_labels
    else:
        new_trials = trials.copy()

    return new_trials, shift
