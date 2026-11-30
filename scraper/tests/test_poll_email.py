"""No network needed: the poller only asks GitHub to run the existing scorer."""
from unittest.mock import MagicMock, patch

from scraper import pollEmail as poller


def test_searches_unread_direct_and_forwarded_without_marking_seen():
    mailbox = MagicMock()
    mailbox.select.return_value = ("OK", [b"1"])
    mailbox.uid.side_effect = [("OK", [b"2 4"]), ("OK", [b"4 9"])]
    with patch.object(poller.imaplib, "IMAP4_SSL", return_value=mailbox):
        result = poller.unread_lgl_uids()
    assert result == frozenset({b"2", b"4", b"9"})
    mailbox.select.assert_called_once_with(poller.MAILBOX, readonly=True)
    assert mailbox.uid.call_count == 2
    mailbox.logout.assert_called_once()
    assert not mailbox.store.called


def test_dispatch_uses_current_workflow_event():
    with patch.object(poller.requests, "post") as post:
        post.return_value.status_code = 204
        poller.trigger_github_action()
    assert post.call_args.kwargs["json"]["event_type"] == "sheet-change"
    assert post.call_args.kwargs["timeout"] == 15


def test_first_poll_and_periodic_heartbeat_dispatch_even_with_no_mail():
    with (patch.object(poller, "unread_lgl_uids", return_value=frozenset()),
          patch.object(poller, "trigger_github_action") as dispatch):
        last_uids, tick = poller.poll_once(frozenset(), None, 100)
        last_uids, tick = poller.poll_once(last_uids, tick, 101)
        last_uids, tick = poller.poll_once(last_uids, tick, 400)
    assert tick == 400
    assert dispatch.call_count == 2


def test_new_notification_wakes_immediately_but_same_message_is_throttled():
    ids = frozenset({b"7"})
    with (patch.object(poller, "unread_lgl_uids", return_value=ids),
          patch.object(poller, "trigger_github_action") as dispatch):
        state, tick = poller.poll_once(frozenset(), 100, 120)
        state, tick = poller.poll_once(state, tick, 180)
    assert state == ids
    assert tick == 120
    dispatch.assert_called_once()


def test_failed_dispatch_does_not_advance_state():
    ids = frozenset({b"7"})
    with (patch.object(poller, "unread_lgl_uids", return_value=ids),
          patch.object(poller, "trigger_github_action", side_effect=RuntimeError("fail"))):
        try:
            poller.poll_once(frozenset(), 100, 120)
        except RuntimeError:
            pass
        else:
            assert False, "Expected retryable dispatch failure"
    with (patch.object(poller, "unread_lgl_uids", return_value=ids),
          patch.object(poller, "trigger_github_action") as dispatch):
        state, tick = poller.poll_once(frozenset(), 100, 180)
    assert (state, tick) == (ids, 180)
    dispatch.assert_called_once()


def test_invalid_imap_search_fails_closed_and_logs_out():
    mailbox = MagicMock()
    mailbox.select.return_value = ("OK", [b"1"])
    mailbox.uid.return_value = ("NO", [b""])
    with patch.object(poller.imaplib, "IMAP4_SSL", return_value=mailbox):
        try:
            poller.unread_lgl_uids()
        except RuntimeError:
            pass
        else:
            assert False, "Expected IMAP error"
    mailbox.logout.assert_called_once()
