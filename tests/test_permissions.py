import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from screenlink.permissions import ACCESSIBILITY, INPUT_MONITORING, SCREEN_CAPTURE


class PermissionTests(unittest.TestCase):
    def test_checks_are_separate_and_use_read_only_apis(self):
        quartz = SimpleNamespace(CGPreflightListenEventAccess=Mock(return_value=True),
                                 CGPreflightPostEventAccess=Mock(return_value=False),
                                 CGRequestPostEventAccess=Mock())
        with patch.dict(sys.modules, {"Quartz": quartz}):
            self.assertIs(INPUT_MONITORING.granted(), True)
            self.assertIs(ACCESSIBILITY.granted(), False)
            self.assertIsNone(SCREEN_CAPTURE.granted())
        quartz.CGRequestPostEventAccess.assert_not_called()

    def test_opens_matching_settings_pane_after_requesting_missing_permission(self):
        quartz = SimpleNamespace(CGPreflightListenEventAccess=lambda: False, CGRequestListenEventAccess=Mock())
        desktop = SimpleNamespace(openUrl=Mock(return_value=True))
        version = SimpleNamespace(current=lambda: SimpleNamespace(majorVersion=lambda: 14))
        with (patch.dict(sys.modules, {"Quartz": quartz}),
              patch("screenlink.permissions.QDesktopServices", desktop),
              patch("screenlink.permissions.QOperatingSystemVersion", version)):
            self.assertTrue(INPUT_MONITORING.open_settings())
        quartz.CGRequestListenEventAccess.assert_called_once_with()
        (url,), _ = desktop.openUrl.call_args
        self.assertEqual(url.toString(),
                         "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_ListenEvent")
