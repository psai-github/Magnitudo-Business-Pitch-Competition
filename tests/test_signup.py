"""Signup regression tests, with no real Firebase or email traffic."""
import io
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import app as site


class Ref:
    def __init__(self, store, key):
        self.store, self.key = store, key

    def get(self, **kwargs):
        return SimpleNamespace(exists=self.key in self.store,
                               to_dict=lambda: dict(self.store.get(self.key, {})))

    def set(self, data):
        self.store[self.key] = dict(data)

    def update(self, data):
        self.store[self.key].update(data)

    def delete(self):
        self.store.pop(self.key, None)


class FakeDB:
    def __init__(self):
        self.store = {}

    def collection(self, name):
        return SimpleNamespace(document=lambda key: Ref(self.store, (name, key)))

    def transaction(self):
        return SimpleNamespace(set=lambda ref, data: ref.set(data),
                               update=lambda ref, data: ref.update(data))


class SignupTests(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB()
        self.users = {}
        self.auth = MagicMock()
        self.auth.UserNotFoundError = site.firebase_auth.UserNotFoundError
        self.auth.get_user_by_email.side_effect = self.lookup
        self.auth.create_user.side_effect = self.create
        self.auth.update_user.side_effect = self.update
        self.email = MagicMock()
        self.now = 1000000
        self.payload = dict(firstName='Test', lastName='Student', email='student@example.com',
                            password='test-password', grade='10th grade')
        for p in [patch.multiple(site, db=self.db, firebase_admin_ready=True,
                                firebase_auth=self.auth, send_email=self.email),
                  patch.object(site.firestore, 'transactional', lambda fn: fn),
                  patch.object(site.time, 'time', lambda: self.now),
                  patch.object(site, '_generate_code', return_value='123456')]:
            p.start()
            self.addCleanup(p.stop)
        self.client = site.app.test_client()
        self.key = ('signup_codes', site._email_doc_id(self.payload['email']))

    def lookup(self, email):
        if email not in self.users:
            raise self.auth.UserNotFoundError('not found')
        return self.users[email]

    def create(self, **kwargs):
        user = SimpleNamespace(**kwargs)
        self.users[user.email] = user
        return user

    def update(self, uid, **kwargs):
        user = next(u for u in self.users.values() if u.uid == uid)
        for k, v in kwargs.items():
            setattr(user, k, v)
        return user

    def send(self):
        return self.client.post('/api/auth/send-signup-code', json=self.payload)

    def verify(self, challenge, code='123456'):
        return self.client.post('/api/auth/verify-signup-code', json={
            'email': self.payload['email'], 'password': self.payload['password'],
            'challenge': challenge, 'code': code})

    def test_email_failure_does_not_create_account_and_can_retry(self):
        self.email.side_effect = RuntimeError('Brevo HTTP 401')
        self.assertEqual(self.send().status_code, 502)
        self.auth.create_user.assert_not_called()
        self.assertEqual(self.db.store[self.key]['status'], 'failed')
        self.assertNotIn('password', self.db.store[self.key])
        self.now += 31
        self.email.side_effect = None
        response = self.send()
        self.assertEqual(response.status_code, 200)
        self.auth.create_user.assert_not_called()
        self.assertEqual(self.verify(response.json['challenge']).status_code, 200)
        self.assertTrue(self.users[self.payload['email']].email_verified)
        self.assertFalse(self.users[self.payload['email']].disabled)
        self.assertNotIn(self.key, self.db.store)

    def test_legacy_disabled_account_can_recover(self):
        self.users[self.payload['email']] = SimpleNamespace(uid='legacy', disabled=True,
                                                           email_verified=False, password='old')
        self.db.store[self.key] = {'uid': 'legacy', 'expiresAt': self.now-100}
        response = self.send()
        self.assertEqual(response.status_code, 200)
        self.auth.update_user.assert_not_called()
        self.now += 31
        resend = self.send()
        self.assertEqual(resend.status_code, 200)
        self.assertEqual(self.verify(response.json['challenge']).status_code, 400)
        self.assertEqual(self.verify(resend.json['challenge']).status_code, 200)
        self.auth.create_user.assert_not_called()
        user = self.users[self.payload['email']]
        self.assertFalse(user.disabled)
        self.assertTrue(user.email_verified)
        self.assertEqual(user.password, self.payload['password'])

    def test_existing_and_unrelated_disabled_users_not_reactivated(self):
        for disabled, verified, pending_uid in [(False, True, 'existing'), (True, True, 'existing'),
                                                   (True, False, 'other')]:
            self.users[self.payload['email']] = SimpleNamespace(uid='existing', disabled=disabled,
                                                               email_verified=verified)
            self.db.store[self.key] = {'uid': pending_uid}
            self.assertEqual(self.send().status_code, 409)
        self.email.assert_not_called()
        self.auth.update_user.assert_not_called()

    def test_resend_cooldown_and_attempt_limit(self):
        challenge = self.send().json['challenge']
        self.assertEqual(self.send().status_code, 429)
        for _ in range(5):
            self.assertEqual(self.verify(challenge, '999999').status_code, 400)
        self.assertEqual(self.verify(challenge).status_code, 400)
        self.auth.create_user.assert_not_called()

    def test_expired_code_rejected(self):
        challenge = self.send().json['challenge']
        self.now += 601
        self.assertEqual(self.verify(challenge).status_code, 400)
        self.auth.create_user.assert_not_called()


class BrevoTests(unittest.TestCase):
    @patch.dict(os.environ, {'EMAIL_PROVIDER': 'brevo', 'BREVO_API_KEY': 'test-key',
                             'BREVO_SENDER_EMAIL': 'verified@example.com'}, clear=True)
    @patch('app.urllib.request.urlopen')
    def test_https_request_and_acceptance(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.status = 201
        response.read.return_value = b'{"messageId":"test-id"}'
        site.send_email('student@example.com', 'Verification', 'Test code')
        req = urlopen.call_args.args[0]
        self.assertEqual(req.full_url, 'https://api.brevo.com/v3/smtp/email')
        self.assertEqual(req.get_header('Api-key'), 'test-key')
        self.assertEqual(json.loads(req.data)['sender']['email'], 'verified@example.com')

    @patch.dict(os.environ, {'EMAIL_PROVIDER': 'brevo', 'BREVO_API_KEY': 'test-key',
                             'BREVO_SENDER_EMAIL': 'verified@example.com'}, clear=True)
    @patch('app.urllib.request.urlopen')
    def test_http_failure_reported(self, urlopen):
        urlopen.side_effect = HTTPError('https://api.brevo.com/v3/smtp/email', 401,
                                       'Unauthorized', {}, io.BytesIO(b'{"code":"unauthorized"}'))
        with self.assertRaisesRegex(RuntimeError, 'Brevo HTTP 401'):
            site.send_email('student@example.com', 'Verification', 'Test code')


if __name__ == '__main__':
    unittest.main()
