import logging
import unittest

from ..controllers.frontend_logging import (MAX_MESSAGE_LENGTH, MAX_STACK_LENGTH,
                                            MAX_URL_LENGTH, FrontendLogging)
from ..tests import ControllerTestCase

# setup_controllers() rewrites _cp_config, so capture the router's value at import time
REQUIRES_AUTHENTICATION = FrontendLogging._cp_config['tools.authenticate.on']  # noqa: E501 pylint: disable=protected-access


class FrontendLoggingSecurityTest(unittest.TestCase):
    def test_js_error_requires_authentication(self):
        self.assertTrue(REQUIRES_AUTHENTICATION)


class FrontendLoggingTest(ControllerTestCase):
    @classmethod
    def setup_server(cls):
        cls.setup_controllers([FrontendLogging], '/test')

    def test_js_error_logged_fields_are_truncated(self):
        payload = {
            'url': 'u' * (MAX_URL_LENGTH * 2),
            'message': 'm' * (MAX_MESSAGE_LENGTH * 2),
            'stack': 's' * (MAX_STACK_LENGTH * 2),
        }
        with self.assertLogs('dashboard.controllers.frontend_logging',
                             level=logging.ERROR) as logs:
            self._post('/test/ui-api/logging/js-error', payload)
        self.assertStatus(200)
        url, message, stack = logs.records[0].args
        self.assertEqual(len(url), MAX_URL_LENGTH)
        self.assertEqual(len(message), MAX_MESSAGE_LENGTH)
        self.assertEqual(len(stack), MAX_STACK_LENGTH)

    def test_js_error_without_stack(self):
        with self.assertLogs('dashboard.controllers.frontend_logging',
                             level=logging.ERROR) as logs:
            self._post('/test/ui-api/logging/js-error', {'url': 'u', 'message': 'm'})
        self.assertStatus(200)
        self.assertIsNone(logs.records[0].args[2])
