import pytest

from config import Settings, load_settings


def test_settings_read_required_and_optional_env():
    cfg = load_settings({
        "DOCUMENTS_TABLE": "documents", "QUEUE_URL": "queue",
        "MAX_FILE_SIZE_BYTES": "32", "UPLOAD_PREFIX": "incoming/",
        "UPLOAD_BUCKET": "bucket", "QUEUE_DELAY_SECONDS": "7",
    })
    assert cfg == Settings("documents", "queue", 32, "incoming/", "bucket", queue_delay_seconds=7)


def test_queue_delay_defaults_to_two_seconds():
    cfg = load_settings({"DOCUMENTS_TABLE": "documents", "QUEUE_URL": "queue"})
    assert cfg.queue_delay_seconds == 2


@pytest.mark.parametrize("delay", [0, 900])
def test_queue_delay_accepts_limits(delay):
    cfg = load_settings({
        "DOCUMENTS_TABLE": "documents", "QUEUE_URL": "queue", "QUEUE_DELAY_SECONDS": str(delay),
    })
    assert cfg.queue_delay_seconds == delay


@pytest.mark.parametrize("delay", ["-1", "901", "1.5"])
def test_invalid_queue_delay_env(delay):
    with pytest.raises(ValueError):
        load_settings({
            "DOCUMENTS_TABLE": "documents", "QUEUE_URL": "queue", "QUEUE_DELAY_SECONDS": delay,
        })


@pytest.mark.parametrize("env", [{}, {"DOCUMENTS_TABLE": "d"}])
def test_missing_required_env(env):
    with pytest.raises(KeyError):
        load_settings(env)


@pytest.mark.parametrize("kwargs", [
    {"max_file_size_bytes": 0}, {"max_file_size_bytes": -1},
    {"upload_prefix": ""}, {"upload_prefix": "uploads"},
    {"queue_delay_seconds": -1}, {"queue_delay_seconds": 901}, {"queue_delay_seconds": 1.5},
])
def test_invalid_configuration(kwargs):
    with pytest.raises(ValueError):
        Settings("documents", "queue", **kwargs)
