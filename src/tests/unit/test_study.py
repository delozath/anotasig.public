"""Invariantes del estudio con muestras sintéticas, sin archivos ni GUI."""

from dataclasses import FrozenInstanceError

import pytest

from anotasig.domain import Channel, Study


def _study(channels):
    return Study(
        source_file="synthetic.signals",
        source_format="synthetic",
        file_sha256="a" * 64,
        channels=channels,
    )


@pytest.mark.parametrize("channel_count", [1, 6, 20])
def test_original_samples_order_metadata_and_common_time(channel_count):
    originals = [[channel, channel + 0.25, -channel - 0.5] for channel in range(channel_count)]
    channels = [Channel(samples, fs_hz=1000) for samples in originals]

    study = _study(channels)

    assert study.source_file == "synthetic.signals"
    assert study.source_format == "synthetic"
    assert study.file_sha256 == "a" * 64
    assert study.channel_count == channel_count
    assert study.sample_count == 3
    assert study.fs_hz == 1000
    assert tuple(study.time(index) for index in range(3)) == (0, 0.001, 0.002)
    for channel_index, samples in enumerate(originals):
        channel = study.channel(channel_index)
        assert channel is channels[channel_index]
        assert channel.sample_count == study.sample_count
        assert channel.fs_hz == study.fs_hz
        assert channel.samples == tuple(samples)
        for sample_index, original in enumerate(samples):
            assert channel.sample(sample_index) is original
            assert study.sample(channel_index, sample_index) is original


@pytest.mark.parametrize("channel_count", [0, 21])
def test_reject_channel_counts_outside_limits(channel_count):
    with pytest.raises(ValueError):
        _study([Channel([1], fs_hz=1000)] * channel_count)


@pytest.mark.parametrize("channel_count", [1, 6, 20])
def test_reject_studies_without_samples(channel_count):
    channels = [Channel([], fs_hz=1000) for _ in range(channel_count)]

    with pytest.raises(ValueError):
        _study(channels)


@pytest.mark.parametrize(
    "second_channel",
    [Channel([1], fs_hz=1000), Channel([1, 2], fs_hz=1000.000000001)],
    ids=["different-N", "different-fs-without-tolerance"],
)
def test_reject_channels_without_common_sample_count_or_frequency(second_channel):
    with pytest.raises(ValueError):
        _study([Channel([1, 2], fs_hz=1000), second_channel])


@pytest.mark.parametrize("fs_hz", [0, -1, float("nan"), float("inf"), -float("inf")])
def test_reject_nonpositive_or_nonfinite_sampling_frequency(fs_hz):
    with pytest.raises(ValueError):
        Channel([1, 2], fs_hz=fs_hz)


def test_large_integer_frequency_is_preserved_in_a_valid_study():
    fs_hz = 10**400
    channel = Channel([1], fs_hz=fs_hz)

    study = _study([channel])

    assert channel.fs_hz is fs_hz
    assert study.fs_hz is fs_hz
    assert study.sample_count == 1
    assert study.sample(0, 0) == 1
    assert study.time(0) == 0.0


def test_optional_channel_name_is_trimmed_frozen_and_defaults_to_missing():
    named = Channel([1], fs_hz=1000, name="  ECG  ")
    unnamed = Channel([2], fs_hz=1000)
    blank = Channel([3], fs_hz=1000, name=" \t ")

    assert named.name == "ECG"
    assert unnamed.name is None
    assert blank.name is None
    with pytest.raises(TypeError, match="name"):
        Channel([1], fs_hz=1000, name=1)
    with pytest.raises(FrozenInstanceError):
        named.name = "EMG"


def test_replaced_sample_indices_are_copied_validated_and_frozen():
    source_indices = [0, 2]
    channel = Channel(
        [3.0, 1.0, 3.0],
        fs_hz=1000,
        replaced_sample_indices=source_indices,
    )
    source_indices.clear()

    assert channel.replaced_sample_indices == (0, 2)
    with pytest.raises(FrozenInstanceError):
        channel.replaced_sample_indices = ()
    with pytest.raises(TypeError, match="índices sustituidos"):
        Channel([1.0], 1, replaced_sample_indices=[True])
    for indices in ([1, 0], [0, 0], [-1], [1]):
        with pytest.raises(ValueError, match="índices sustituidos"):
            Channel([1.0], 1, replaced_sample_indices=indices)


@pytest.mark.parametrize("index, error", [(-1, IndexError), (2, IndexError), (0.5, TypeError)])
def test_sample_and_time_access_require_a_valid_sample_index(index, error):
    study = _study([Channel([10, 20], fs_hz=4)])

    with pytest.raises(error):
        study.channel(0).sample(index)
    with pytest.raises(error):
        study.sample(0, index)
    with pytest.raises(error):
        study.time(index)


@pytest.mark.parametrize("index, error", [(-1, IndexError), (1, IndexError), (True, TypeError)])
def test_access_requires_a_valid_channel_index(index, error):
    study = _study([Channel([10, 20], fs_hz=4)])

    with pytest.raises(error):
        study.channel(index)
    with pytest.raises(error):
        study.sample(index, 0)


def test_copied_containers_and_frozen_metadata_keep_invariants_after_external_mutation():
    source_samples = [10, 20]
    channel = Channel(source_samples, fs_hz=4)
    source_channels = [channel]
    study = _study(source_channels)

    source_samples[0] = 99
    source_samples.append(30)
    source_channels.clear()

    assert study.channel_count == 1
    assert study.sample_count == 2
    assert study.fs_hz == 4
    assert study.channel(0).samples == (10, 20)
    assert study.sample(0, 0) == 10
    assert study.time(1) == 0.25
    for instance, attribute, value in (
        (channel, "samples", (99,)),
        (channel, "fs_hz", 8),
        (study, "channels", ()),
        (study, "source_file", "changed.signals"),
    ):
        with pytest.raises(FrozenInstanceError):
            setattr(instance, attribute, value)
    with pytest.raises(TypeError):
        study.channels[0] = Channel([99], fs_hz=8)
    with pytest.raises(TypeError):
        channel.samples[0] = 99
