import logging

from mycoder.logging_setup import LOGGER_NAME, setup_logging

SECRET = "sk-1234567890abcd"


def test_log_file_is_redacted(tmp_path):
    log_dir = tmp_path / "logs"
    setup_logging(log_dir, [SECRET, ""])
    log = logging.getLogger("mycoder.x")
    log.info("key=%s", SECRET)
    log.warning("inline %s here", f"Bearer {SECRET}")
    for h in logging.getLogger(LOGGER_NAME).handlers:
        h.flush()
    text = (log_dir / "mycoder.log").read_text(encoding="utf-8")
    assert "sk-****abcd" in text
    assert SECRET not in text
    # cleanup so later tests don't write into tmp dirs
    for h in list(logging.getLogger(LOGGER_NAME).handlers):
        logging.getLogger(LOGGER_NAME).removeHandler(h)
        h.close()
