# -*- coding: utf-8 -*-
"""Tests for alerts module — multi-recipient SMTP delivery."""
from __future__ import annotations

import pytest
from unittest.mock import MagicMock, patch, call

from mgr_module import MgrModule

from alerts.module import Alerts


HEALTH_OK = {
    'status': 'HEALTH_OK',
    'checks': {},
}

HEALTH_WARN = {
    'status': 'HEALTH_WARN',
    'checks': {
        'OSD_DOWN': {
            'severity': 'HEALTH_WARN',
            'summary': {'message': '1 osds down', 'count': 1},
            'detail': [{'message': 'osd.0 is down'}],
        }
    },
}


def _make_alerts(**overrides) -> Alerts:
    """Create an Alerts instance bypassing MgrModule.__init__."""
    mod = object.__new__(Alerts)
    mod._logger = MagicMock()

    defaults = {
        'smtp_host': 'smtp.example.com',
        'smtp_destination': 'user@example.com',
        'smtp_port': 465,
        'smtp_ssl': True,
        'smtp_user': '',
        'smtp_password': '',
        'smtp_sender': 'ceph@example.com',
        'smtp_from_name': 'Ceph Cluster',
    }
    defaults.update(overrides)
    for k, v in defaults.items():
        setattr(mod, k, v)

    return mod


class TestRecipientParsing:
    """Verify smtp_destination is split and stripped correctly."""

    def test_single_recipient(self):
        mod = _make_alerts(smtp_destination='alice@example.com')
        with patch('alerts.module.smtplib') as mock_smtplib:
            mock_server = MagicMock()
            mock_smtplib.SMTP_SSL.return_value = mock_server
            result = mod._send_alert_smtp(HEALTH_OK, {})

        mock_server.sendmail.assert_called_once()
        _, recipients, _ = mock_server.sendmail.call_args[0]
        assert recipients == ['alice@example.com']
        assert result is None

    def test_multiple_recipients_with_spaces(self):
        mod = _make_alerts(
            smtp_destination='alice@example.com, bob@example.com, carol@example.com'
        )
        with patch('alerts.module.smtplib') as mock_smtplib:
            mock_server = MagicMock()
            mock_smtplib.SMTP_SSL.return_value = mock_server
            mod._send_alert_smtp(HEALTH_OK, {})

        _, recipients, _ = mock_server.sendmail.call_args[0]
        assert recipients == [
            'alice@example.com',
            'bob@example.com',
            'carol@example.com',
        ]

    def test_multiple_recipients_without_spaces(self):
        mod = _make_alerts(
            smtp_destination='alice@example.com,bob@example.com'
        )
        with patch('alerts.module.smtplib') as mock_smtplib:
            mock_server = MagicMock()
            mock_smtplib.SMTP_SSL.return_value = mock_server
            mod._send_alert_smtp(HEALTH_OK, {})

        _, recipients, _ = mock_server.sendmail.call_args[0]
        assert recipients == ['alice@example.com', 'bob@example.com']

    def test_trailing_comma_ignored(self):
        mod = _make_alerts(smtp_destination='alice@example.com,')
        with patch('alerts.module.smtplib') as mock_smtplib:
            mock_server = MagicMock()
            mock_smtplib.SMTP_SSL.return_value = mock_server
            mod._send_alert_smtp(HEALTH_OK, {})

        _, recipients, _ = mock_server.sendmail.call_args[0]
        assert recipients == ['alice@example.com']

    def test_extra_whitespace_stripped(self):
        mod = _make_alerts(
            smtp_destination='  alice@example.com ,  bob@example.com  '
        )
        with patch('alerts.module.smtplib') as mock_smtplib:
            mock_server = MagicMock()
            mock_smtplib.SMTP_SSL.return_value = mock_server
            mod._send_alert_smtp(HEALTH_OK, {})

        _, recipients, _ = mock_server.sendmail.call_args[0]
        assert recipients == ['alice@example.com', 'bob@example.com']

    def test_empty_destination_returns_error(self):
        mod = _make_alerts(smtp_destination='')
        result = mod._send_alert_smtp(HEALTH_OK, {})

        assert result is not None
        assert 'ALERTS_SMTP_ERROR' in result
        assert 'no recipients' in result['ALERTS_SMTP_ERROR']['summary']

    def test_only_commas_returns_error(self):
        mod = _make_alerts(smtp_destination=',,,')
        result = mod._send_alert_smtp(HEALTH_OK, {})

        assert result is not None
        assert 'ALERTS_SMTP_ERROR' in result


class TestEmailHeaders:
    """Verify the To: header contains cleaned addresses."""

    def test_to_header_has_cleaned_recipients(self):
        mod = _make_alerts(
            smtp_destination='alice@example.com, bob@example.com'
        )
        with patch('alerts.module.smtplib') as mock_smtplib:
            mock_server = MagicMock()
            mock_smtplib.SMTP_SSL.return_value = mock_server
            mod._send_alert_smtp(HEALTH_OK, {})

        _, _, message = mock_server.sendmail.call_args[0]
        assert 'To: alice@example.com, bob@example.com' in message


class TestSmtpConnection:
    """Verify SMTP connection and auth behavior."""

    def test_ssl_connection(self):
        mod = _make_alerts(smtp_ssl=True)
        with patch('alerts.module.smtplib') as mock_smtplib:
            mock_server = MagicMock()
            mock_smtplib.SMTP_SSL.return_value = mock_server
            mod._send_alert_smtp(HEALTH_OK, {})

        mock_smtplib.SMTP_SSL.assert_called_once()
        mock_server.quit.assert_called_once()

    def test_non_ssl_connection(self):
        mod = _make_alerts(smtp_ssl=False)
        with patch('alerts.module.smtplib') as mock_smtplib:
            mock_server = MagicMock()
            mock_smtplib.SMTP.return_value = mock_server
            mod._send_alert_smtp(HEALTH_OK, {})

        mock_smtplib.SMTP.assert_called_once()

    def test_auth_when_password_set(self):
        mod = _make_alerts(smtp_user='user', smtp_password='pass')
        with patch('alerts.module.smtplib') as mock_smtplib:
            mock_server = MagicMock()
            mock_smtplib.SMTP_SSL.return_value = mock_server
            mod._send_alert_smtp(HEALTH_OK, {})

        mock_server.login.assert_called_once_with('user', 'pass')

    def test_no_auth_when_no_password(self):
        mod = _make_alerts(smtp_password='')
        with patch('alerts.module.smtplib') as mock_smtplib:
            mock_server = MagicMock()
            mock_smtplib.SMTP_SSL.return_value = mock_server
            mod._send_alert_smtp(HEALTH_OK, {})

        mock_server.login.assert_not_called()

    def test_smtp_error_returns_health_check(self):
        mod = _make_alerts()
        with patch('alerts.module.smtplib') as mock_smtplib:
            mock_smtplib.SMTP_SSL.side_effect = Exception('connection refused')
            result = mod._send_alert_smtp(HEALTH_OK, {})

        assert result is not None
        assert 'ALERTS_SMTP_ERROR' in result

    def test_health_warn_with_diff(self):
        mod = _make_alerts(
            smtp_destination='alice@example.com, bob@example.com'
        )
        diff = {
            'new': {
                'OSD_DOWN': HEALTH_WARN['checks']['OSD_DOWN']
            }
        }
        with patch('alerts.module.smtplib') as mock_smtplib:
            mock_server = MagicMock()
            mock_smtplib.SMTP_SSL.return_value = mock_server
            mod._send_alert_smtp(HEALTH_WARN, diff)

        _, _, message = mock_server.sendmail.call_args[0]
        assert '--- New ---' in message
        assert 'OSD_DOWN' in message
