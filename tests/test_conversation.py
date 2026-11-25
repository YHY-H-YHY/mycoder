from mycoder.conversation import Conversation
from mycoder.providers.base import ChatMessage

U = ChatMessage("user", "hi")
A = ChatMessage("assistant", "hello")


def test_no_callbacks_unchanged():
    conv = Conversation()
    conv.commit([U, A])
    assert conv.snapshot() == [U, A]
    conv.replace([A])
    assert conv.history == [A]


def test_callbacks_called_with_segments():
    commits, replaces = [], []
    conv = Conversation(on_commit=commits.append, on_replace=replaces.append)
    conv.commit([U, A])
    conv.commit([U])
    conv.commit([])
    conv.replace([A])
    assert commits == [[U, A], [U]]
    assert replaces == [[A]]


def test_initial_history_does_not_notify():
    commits = []
    conv = Conversation([U, A], on_commit=commits.append)
    assert conv.history == [U, A]
    assert commits == []
    conv.append_unsaved([U])
    assert commits == [] and conv.history == [U, A, U]


def test_failing_callback_keeps_history(caplog):
    def boom(_):
        raise RuntimeError("disk")

    conv = Conversation(on_commit=boom, on_replace=boom)
    conv.commit([U])
    conv.replace([U, A])
    assert conv.history == [U, A]
    assert "callback failed" in caplog.text


def test_initial_history_is_copied():
    source = [U]
    conv = Conversation(source)
    conv.commit([A])
    assert source == [U]
