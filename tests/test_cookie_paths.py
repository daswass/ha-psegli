"""Offline cookie behavior through real requests preparation and response hooks."""
from email.message import Message
import types
import unittest

import requests
from requests.adapters import BaseAdapter
from urllib3._collections import HTTPHeaderDict
from test_chart_series import PSEGLIClient

HOST = 'mysmartenergy.psegliny.com'
BASE = 'https://' + HOST


class CookieAdapter(BaseAdapter):
    def __init__(self, headers):
        self.headers = headers

    def send(self, request, **kwargs):
        message = Message()
        raw_headers = HTTPHeaderDict()
        for header in self.headers:
            message.add_header('Set-Cookie', header)
            raw_headers.add('Set-Cookie', header)
        response = requests.Response()
        response.status_code = 200
        response.url = request.url
        response.request = request
        response._content = b'not a provider response'
        response.raw = types.SimpleNamespace(
            headers=raw_headers, _original_response=types.SimpleNamespace(msg=message))
        return response

    def close(self):
        pass


def apply(client, path, *headers):
    client.session.mount('https://', CookieAdapter(headers))
    client.session.get(BASE + path)


def header(client, path='/Dashboard', scheme='https', host=HOST):
    return client.session.prepare_request(requests.Request(
        'GET', scheme + '://' + host + path)).headers.get('Cookie', '')


class CookiePaths(unittest.TestCase):
    def test_scoped_rotation_and_deletion_preserve_root_seed(self):
        for path_attribute in ['', '; Path=', '; Path=/Dashboard', '; Path=not-root']:
            for deletion in ['', '; Max-Age=0', '; Expires=Thu, 01 Jan 1970 00:00:00 GMT']:
                for domain in ['', '; Domain=' + HOST, '; Domain=.' + HOST, '; Domain=.psegliny.com']:
                    with self.subTest(path=path_attribute, deletion=deletion, domain=domain):
                        client = PSEGLIClient('MM_SID=seed; OTHER=keep')
                        apply(client, '/Dashboard/Chart',
                              'MM_SID=scoped; Secure' + path_attribute + deletion + domain)
                        self.assertIn('MM_SID=seed', header(client))
                        self.assertIn('MM_SID=seed', header(client, '/Dashboard/ChartData'))
                        self.assertIn('MM_SID', client._bootstrap_names)
                        scoped = not deletion and path_attribute != '; Path=not-root'
                        self.assertEqual('MM_SID=scoped' in header(client), bool(scoped))
                        self.assertEqual('MM_SID=scoped' in header(client, '/Dashboard/ChartData'), bool(scoped))
                        self.assertNotIn('scoped', header(client, '/'))
                        self.assertIn('OTHER=keep', header(client))

    def test_root_rotation_and_deletion_reconcile_bootstrap(self):
        # Missing Path on /Dashboard defaults to /, unlike /Dashboard/Chart.
        for response_path, path_attribute in [('/Dashboard', ''), ('/Dashboard/Chart', '; Path=/')]:
            for domain in ['', '; Domain=' + HOST, '; Domain=.' + HOST, '; Domain=psegliny.com', '; Domain=.psegliny.com']:
                for deletion in ['', '; Max-Age=0', '; Expires=Thu, 01 Jan 1970 00:00:00 GMT']:
                    with self.subTest(response_path=response_path, domain=domain, deletion=deletion):
                        client = PSEGLIClient('MM_SID=seed')
                        apply(client, response_path, 'MM_SID=rotated; Secure' + path_attribute + domain + deletion)
                        for target in ['/Dashboard', '/Dashboard/ChartData', '/']:
                            self.assertNotIn('seed', header(client, target))
                            self.assertEqual(header(client, target).count('MM_SID='), 0 if deletion else 1)
                        self.assertNotIn('MM_SID', client._bootstrap_names)

    def test_multiple_headers_variants_and_roundtrip(self):
        client = PSEGLIClient('MM_SID=seed; OTHER=keep')
        apply(client, '/Dashboard/Chart',
              'MM_SID=nested; Path=/Dashboard; Secure',
              'MM_SID=root; Domain=.psegliny.com; Path=/; Secure',
              'THIRD=hostonly; Path=/; Secure')
        self.assertEqual(header(client, '/Dashboard/ChartData').count('MM_SID='), 2)
        self.assertNotIn('seed', header(client))
        self.assertIn('MM_SID=root', header(client, '/'))
        self.assertNotIn('nested', header(client, '/'))
        apply(client, '/Dashboard/Chart', 'MM_SID=; Max-Age=0; Path=/Dashboard')
        self.assertNotIn('nested', header(client))
        self.assertIn('MM_SID=root', header(client))
        state = client.export_session()
        third = next(c for c in state if c['name'] == 'THIRD')
        self.assertFalse(third['domain_specified'])
        self.assertTrue(third['secure'])
        restored = PSEGLIClient('')
        restored.restore_session(state)
        restored._bootstrap_names = client._bootstrap_names.copy()
        for target in ['/', '/Dashboard', '/Dashboard/ChartData']:
            self.assertEqual(header(client, target), header(restored, target))
        self.assertEqual(header(restored, scheme='http'), '')
        self.assertNotIn('hostonly', header(restored, host='other.psegliny.com'))
        self.assertIn('MM_SID=root', header(restored, host='other.psegliny.com'))

    def test_foreign_response_and_unrelated_domain_cannot_reconcile(self):
        for domain in ['evil.invalid', 'com', 'other.psegliny.com']:
            client = PSEGLIClient('MM_SID=seed')
            apply(client, '/Dashboard/Chart', 'MM_SID=no; Path=/; Domain=' + domain)
            self.assertIn('MM_SID=seed', header(client))
        client.session.mount('https://', CookieAdapter(['MM_SID=no; Path=/']))
        client.session.get('https://unrelated.invalid/Dashboard')
        self.assertIn('MM_SID=seed', header(client))
