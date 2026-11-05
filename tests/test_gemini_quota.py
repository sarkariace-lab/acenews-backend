"""Quota behaviour is unit-tested without provider credentials or network traffic."""
import sys
import types
import unittest
from unittest.mock import patch


try:
    import feedparser  # noqa: F401
except ModuleNotFoundError:
    sys.modules['feedparser'] = types.ModuleType('feedparser')

try:
    import firebase_admin  # noqa: F401
except ModuleNotFoundError:
    firebase = types.ModuleType('firebase_admin')
    credentials = types.ModuleType('firebase_admin.credentials')
    firestore = types.ModuleType('firebase_admin.firestore')
    firebase.credentials = credentials
    firebase.firestore = firestore
    sys.modules.update({
        'firebase_admin': firebase,
        'firebase_admin.credentials': credentials,
        'firebase_admin.firestore': firestore,
    })

import current_affairs as publisher


class Response:
    def __init__(self, status_code, data=None, headers=None):
        self.status_code = status_code
        self._data = data if data is not None else {'candidates': []}
        self.headers = headers or {}

    def json(self):
        return self._data


class GeminiQuotaTests(unittest.TestCase):
    payload = {'contents': [{'parts': [{'text': 'source-grounded fixture'}]}]}

    def setUp(self):
        publisher.GEMINI_API_KEY = 'fixture-key'
        publisher.GEMINI_MODELS = ['fixture-primary', 'fixture-fallback']
        publisher.GEMINI_MAX_ATTEMPTS_PER_MODEL = 2
        publisher.GEMINI_MAX_REQUESTS_PER_RUN = 12
        publisher.GEMINI_MAX_INPUT_TOKENS_PER_RUN = 48000
        publisher.GEMINI_MIN_REQUEST_INTERVAL_SECONDS = 0
        publisher.GEMINI_MAX_RETRY_AFTER_SECONDS = 30
        publisher.reset_gemini_runtime_state()

    def test_429_opens_global_circuit_without_fallback_storm(self):
        with patch.object(publisher.requests, 'post', return_value=Response(429, headers={'Retry-After': '120'})) as post:
            self.assertEqual(publisher.request_gemini_with_fallback(self.payload), (None, 'provider_http_429'))
            self.assertEqual(publisher.request_gemini_with_fallback(self.payload),
                             (None, 'gemini_global_circuit_provider_http_429'))
        summary = publisher.gemini_runtime_summary()
        self.assertEqual(post.call_count, 1)
        self.assertEqual(summary['http_429'], 1)
        self.assertTrue(summary['global_circuit_open'])
        self.assertEqual(summary['global_circuit_skips'], 1)
        self.assertEqual(summary['retry_after_seconds'], 120.0)

    def test_503_retries_current_model_once_with_no_fallback_on_success(self):
        responses = [Response(503), Response(200, {'candidates': [{'content': {'parts': []}}]})]
        with patch.object(publisher.requests, 'post', side_effect=responses) as post, \
             patch.object(publisher.time, 'sleep') as sleep:
            data, model = publisher.request_gemini_with_fallback(self.payload)
        self.assertEqual(model, 'fixture-primary')
        self.assertIn('candidates', data)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(sleep.call_count, 1)
        self.assertEqual(publisher.gemini_runtime_summary()['http_503'], 1)

    def test_request_budget_skips_network_after_configured_limit(self):
        publisher.GEMINI_MAX_REQUESTS_PER_RUN = 1
        with patch.object(publisher.requests, 'post', return_value=Response(200)) as post:
            self.assertEqual(publisher.request_gemini_with_fallback(self.payload)[1], 'fixture-primary')
            self.assertEqual(publisher.request_gemini_with_fallback(self.payload),
                             (None, 'gemini_request_budget_exhausted'))
        self.assertEqual(post.call_count, 1)
        self.assertEqual(publisher.gemini_runtime_summary()['request_budget_skips'], 1)


if __name__ == '__main__':
    unittest.main()
