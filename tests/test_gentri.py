import random

import numpy as np
import pandas as pd
import pytest

from chainsaw import gentri_utils as gen


def test_shuffle_preserves_rows_with_duplicate_indices():
    df = pd.DataFrame({'value': range(7)}, index=[1, 1, 4, 4, 4, 9, 9])
    result = gen.shuffle_dataframe(df, block_size=3)
    assert sorted(result.value) == list(range(7))
    assert set(result.value[:3]) == {0, 1, 2}
    assert set(result.value[3:6]) == {3, 4, 5}
    assert result.value.iloc[6] == 6


def test_empty_shuffle_and_repeat():
    df = pd.DataFrame({'value': pd.Series(dtype='int64')})
    pd.testing.assert_frame_equal(gen.shuffle_dataframe(df), df)
    result = gen.repeat_dataframe(pd.DataFrame({'value': [1]}), 0)
    pd.testing.assert_frame_equal(result, df)
    assert len(gen.shuffle([])) == 0


@pytest.mark.parametrize('block_size', [0, -1, 1.5])
def test_invalid_block_sizes(block_size):
    with pytest.raises(ValueError):
        gen.shuffle([1, 2], block_size)


@pytest.mark.parametrize('count', [0, 999, 10000, 20000])
def test_balancing_never_reuses_images(count):
    shown = [count, count, count]
    selected = gen.balance_draw(shown, load=3)
    assert len(set(selected)) == 3
    assert shown == [count + 1] * 3
    positions = [[count] * 3 for _ in range(3)]
    selected = gen.balance_image_position(positions)
    assert len(set(selected)) == 3
    assert sum(map(sum, positions)) == 9 * count + 3


def test_impossible_balancing_does_not_change_counters():
    shown = [0, 0]
    with pytest.raises(ValueError):
        gen.balance_draw(shown, load=3)
    assert shown == [0, 0]
    with pytest.raises(ValueError):
        gen.balance_image_position([[0, 0, 0], [0, 0, 0]])


@pytest.mark.parametrize('full_circle', [True, False])
def test_orientation_spacing_and_units(full_circle):
    period = 360 if full_circle else 180
    for seed in range(20):
        np.random.seed(seed)
        angles, success = gen.generate_orientations(6, min_ori_diff=15,
                                                     full_circle=full_circle)
        assert success
        distance = abs(angles[:, None] - angles[None, :])
        distance = np.minimum(distance, period - distance)
        np.fill_diagonal(distance, period)
        assert distance.min() >= 15
        np.random.seed(seed)
        radians, _ = gen.generate_orientations(6, min_ori_diff=15,
                                               full_circle=full_circle,
                                               to_radians=True)
        np.testing.assert_allclose(radians, np.deg2rad(angles))


@pytest.mark.parametrize(
    ('ignore_cardinal', 'first_available'),
    [(False, -180), (True, -174), (2, -177), (np.bool_(True), -174)],
)
def test_orientation_cardinal_exclusion(monkeypatch, ignore_cardinal,
                                        first_available):
    monkeypatch.setattr(np.random, 'choice', lambda values: values[0])
    angles, success = gen.generate_orientations(
        1, min_ori_diff=0, ignore_cardinal=ignore_cardinal,
    )
    assert success
    assert angles[0] == first_available


@pytest.mark.parametrize('ignore_cardinal', [-1, 2.5, None])
def test_orientation_cardinal_exclusion_validation(ignore_cardinal):
    error = ValueError if ignore_cardinal == -1 else TypeError
    with pytest.raises(error):
        gen.generate_orientations(1, ignore_cardinal=ignore_cardinal)


def test_rotate_stimuli_uses_all_columns_and_preserves_missing(monkeypatch):
    monkeypatch.setattr(random, 'choice', lambda values: 1)
    df = pd.DataFrame({'a': [0, 1, -1, np.nan], 'b': [2, 0, 1, -1]})
    result, shift = gen.rotate_stim_index(df, ['a', 'b'])
    assert shift == 1
    np.testing.assert_equal(result.a.values, [1, 2, -1, np.nan])
    assert result.b.tolist() == [0, 1, 2, -1]


def test_rotate_conditions_within_preserves_complete_rows(monkeypatch):
    monkeypatch.setattr(random, 'choice', lambda values: 1)
    df = pd.DataFrame({'cond': ['A', 'B', 'A', 'B'], 'block': [1, 1, 2, 2],
                       'payload': [10, 20, 30, 40]})
    result, shift = gen.rotate_conditions(df, 'cond', within='block == 2')
    assert shift == 1
    assert result.cond.tolist() == ['A', 'B', 'B', 'A']
    assert result.payload.tolist() == [10, 20, 40, 30]
    assert df.payload.tolist() == [10, 20, 30, 40]


def test_rotate_conditions_rejects_unequal_groups():
    df = pd.DataFrame({'cond': ['A', 'A', 'B'], 'value': [1, 2, 3]})
    with pytest.raises(ValueError, match='equal condition counts'):
        gen.rotate_conditions(df, 'cond')
