import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

with patch.dict(os.environ, {
    'AUTH_USERNAME': 'model-fixture', 'AUTH_PASSWORD': 'fixture-only', 'AUTH_SECRET': 'fixture-signing-key-' * 3,
}):
    from app.services import kimi_models, review_ai
    from app.services.runtime_state import RuntimeStore


class KimiModelTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = RuntimeStore(folder.name)
        for target, value in [
            ('ai_base_url', 'https://api.kimi.com/coding/v1'), ('ai_model', 'k3.1-pro'),
            ('ai_api_key', 'test-only-ai-key'), ('ai_model_auto_update', True),
        ]:
            patcher = patch.object(kimi_models.settings, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(kimi_models, 'RuntimeStore', return_value=self.store)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_numeric_version_ignores_highspeed_and_preview(self):
        response = Mock(status_code=200)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.iter_content.return_value = [json.dumps({'data': [{'id': identifier} for identifier in (
            'k3.2-pro', 'k3.10-pro', 'k4-pro-highspeed', 'k4-pro-preview', 'k3-256k',
        )]}).encode()]
        with patch.object(kimi_models.requests, 'get', return_value=response) as remote:
            candidate = kimi_models.discover_pro(kimi_models.settings.ai_base_url, (3, 1, 0))
        self.assertEqual(candidate, 'k3.10-pro')
        self.assertFalse(remote.call_args.kwargs['allow_redirects'])

    def test_upgrade_only_after_probe_and_once_per_day(self):
        with patch.object(kimi_models, 'discover_pro', return_value='k3.2-pro') as lookup, \
                patch.object(review_ai, 'verify_review_model') as verify:
            self.assertEqual(kimi_models.resolve_model(), 'k3.1-pro')
            lookup.assert_not_called()
            self.assertEqual(kimi_models.resolve_model(refresh=True), 'k3.2-pro')
            self.assertEqual(kimi_models.resolve_model(refresh=True), 'k3.2-pro')
            self.assertEqual(kimi_models.resolve_model(), 'k3.2-pro')
            lookup.assert_called_once()
            verify.assert_called_once_with('k3.2-pro')

    def test_bad_probe_uses_last_verified_model(self):
        self.store.write(kimi_models.STATE, {
            'model': 'k3.2-pro', 'fixed': 'k3.1-pro', 'base': kimi_models.settings.ai_base_url, 'checked_at': 0,
        })
        with patch.object(kimi_models, 'discover_pro', return_value='k3.3-pro'), \
                patch.object(review_ai, 'verify_review_model', side_effect=review_ai.AuditUnavailable('unavailable')):
            self.assertEqual(kimi_models.resolve_model(refresh=True), 'k3.2-pro')

    def test_silent_provider_fallback_is_rejected(self):
        response = Mock(status_code=200)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.iter_content.return_value = [b'{"model":"kimi-for-coding"}']
        with patch.object(review_ai.requests, 'post', return_value=response), self.assertRaisesRegex(
                review_ai.AuditUnavailable, '实际型号'):
            review_ai.verify_review_model('k3.2-pro')
