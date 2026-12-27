"""Offline regressions for adopted PR19 validation and explicit PR20 windows."""
from datetime import datetime
import types
import unittest
from unittest.mock import patch
import requests
from test_chart_series import PSEGLIClient


def response(body='<input value="token" name="__RequestVerificationToken">', status=200):
    result = requests.Response()
    result.status_code = status
    result.url = 'https://mysmartenergy.psegliny.com/Dashboard'
    result.headers['Content-Type'] = 'text/html'
    result._content = body.encode()
    return result


class ClientValidation(unittest.TestCase):
    def setUp(self):
        self.client = PSEGLIClient('MM_SID=old')
        self.addCleanup(self.client.session.close)

    def test_dashboard_requires_nonempty_token_and_tolerates_attribute_order(self):
        with patch.object(self.client.session, 'get', return_value=response()):
            self.assertTrue(self.client._test_connection_sync())
            self.assertEqual(self.client._get_dashboard_page()[1], 'token')
        for body in ['<html></html>', '<input name="__RequestVerificationToken" value="">']:
            with patch.object(self.client.session, 'get', return_value=response(body)):
                for method in [self.client._test_connection_sync, self.client._get_dashboard_page]:
                    with self.assertRaises(Exception) as caught:
                        method()
                    self.assertEqual(type(caught.exception).__name__, 'InvalidAuth')

    def test_transport_errors_are_not_authentication_errors(self):
        for error in [requests.Timeout(), requests.ConnectionError(), requests.exceptions.SSLError()]:
            with patch.object(self.client.session, 'get', side_effect=error):
                for method in [self.client._test_connection_sync, self.client._get_usage_data_sync]:
                    with self.assertRaises(ConnectionError):
                        method()
                self.assertEqual(self.client.cookie, 'MM_SID=old')

    def test_explicit_window_is_not_replaced_by_days_back(self):
        start, end = datetime(2026, 1, 2), datetime(2026, 1, 29)
        with patch.object(self.client, '_test_connection_sync'), patch.object(self.client, '_get_dashboard_page', return_value=('', 'token')), patch.object(self.client, '_setup_chart_context') as setup, patch.object(self.client, '_get_chart_data', return_value={}):
            self.client._get_usage_data_sync(start, end, days_back=365)
            setup.assert_called_once_with('token', start, end)
            with self.assertRaises(ValueError):
                self.client._get_usage_data_sync(start_date=start)

    def test_chart_form_explicit_range_flags(self):
        result = response('{}')
        with patch.object(self.client.session, 'post', return_value=result) as post:
            self.client._setup_chart_context('token', datetime(2026, 1, 2), datetime(2026, 1, 29))
            data = post.call_args.kwargs['data']
            self.assertEqual((data['Start'], data['End']), ('2026-01-02', '2026-01-29'))
            self.assertEqual((data['MaintainMaxDate'], data['SelectedViaDateRange']), ('false', 'True'))
