import base64
import json
import time
import unittest
from unittest.mock import MagicMock, patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from .. import mgr
from ..exceptions import ExpiredSignatureError, InvalidAlgorithmError, InvalidTokenError
from ..services.auth import AuthType, JwtManager
from ..services.auth.oauth2 import OAuth2

ISSUER = 'https://idp.example.com/realms/ceph'
END_SESSION = f'{ISSUER}/protocol/openid-connect/logout'
JWKS_URI = f'{ISSUER}/protocol/openid-connect/certs'
CLIENT_ID = 'ceph-dashboard-client'


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


def _b64_json(data: dict) -> str:
    return _b64(json.dumps(data).encode())


def _b64_int(value: int) -> str:
    return _b64(value.to_bytes((value.bit_length() + 7) // 8, 'big'))


class OAuth2LogoutTest(unittest.TestCase):

    def setUp(self):
        mgr.get_module_option.side_effect = None
        mgr.get_module_option.return_value = ''
        mgr.get_module_option_ex.return_value = 'cephadm'
        patcher = patch('dashboard.services.orchestrator.OrchClient.instance')
        self.orch = MagicMock()
        patcher.start().return_value = self.orch
        self.addCleanup(patcher.stop)
        self.orch.available.return_value = True
        self.orch.services.list.return_value = (
            [{'service_type': 'oauth2-proxy', 'spec': {'oidc_issuer_url': f'{ISSUER}/'}}], 1)

    @patch('dashboard.services.auth.oauth2.requests.get')
    def test_logout_uses_configured_issuer(self, mock_get):
        mock_get.return_value = MagicMock(
            status_code=200, text=f'{{"end_session_endpoint": "{END_SESSION}"}}')

        url = OAuth2.get_logout_redirect_url()

        mock_get.assert_called_once_with(f'{ISSUER}/.well-known/openid-configuration',
                                         timeout=10)
        self.orch.services.list.assert_called_once_with(service_type='oauth2-proxy')
        self.assertEqual(
            url,
            '/oauth2/sign_out?rd=https%3A%2F%2Fidp.example.com%2Frealms%2Fceph'
            '%2Fprotocol%2Fopenid-connect%2Flogout')

    @patch('dashboard.services.auth.oauth2.requests.get')
    def test_logout_without_oauth2_proxy_skips_idp(self, mock_get):
        self.orch.services.list.return_value = ([], 0)

        self.assertEqual(OAuth2.get_logout_redirect_url(), '/oauth2/sign_out')
        mock_get.assert_not_called()

    @patch('dashboard.services.auth.oauth2.requests.get')
    def test_logout_without_orchestrator_skips_idp(self, mock_get):
        self.orch.available.return_value = False

        self.assertEqual(OAuth2.get_logout_redirect_url(), '/oauth2/sign_out')
        mock_get.assert_not_called()

    @patch('dashboard.services.auth.oauth2.requests.get')
    def test_logout_without_end_session_endpoint(self, mock_get):
        mock_get.return_value = MagicMock(status_code=200, text='{}')

        self.assertEqual(OAuth2.get_logout_redirect_url(), '/oauth2/sign_out')


class OAuth2VerifyTokenTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.ec_key = ec.generate_private_key(ec.SECP256R1())
        rsa_numbers = cls.rsa_key.public_key().public_numbers()
        ec_numbers = cls.ec_key.public_key().public_numbers()
        cls.jwks = {'keys': [
            {'kid': 'rsa-1', 'kty': 'RSA', 'e': _b64_int(rsa_numbers.e),
             'n': _b64_int(rsa_numbers.n)},
            {'kid': 'ec-1', 'kty': 'EC', 'crv': 'P-256',
             'x': _b64(ec_numbers.x.to_bytes(32, 'big')),
             'y': _b64(ec_numbers.y.to_bytes(32, 'big'))},
        ]}

    def setUp(self):
        # pylint: disable=protected-access
        OAuth2._jwks = {}
        OAuth2._jwks_issuer = None
        OAuth2._jwks_fetched_at = 0.0
        mgr.get_module_option_ex.return_value = 'cephadm'
        patcher = patch('dashboard.services.orchestrator.OrchClient.instance')
        self.orch = MagicMock()
        patcher.start().return_value = self.orch
        self.addCleanup(patcher.stop)
        self.orch.available.return_value = True
        self.orch.services.list.return_value = ([{
            'service_type': 'oauth2-proxy',
            'spec': {'oidc_issuer_url': ISSUER, 'client_id': CLIENT_ID}}], 1)
        get_patcher = patch('dashboard.services.auth.oauth2.requests.get',
                            side_effect=self._idp_response)
        self.mock_get = get_patcher.start()
        self.addCleanup(get_patcher.stop)

    def _idp_response(self, url, **_kwargs):
        body = {
            f'{ISSUER}/.well-known/openid-configuration': {'jwks_uri': JWKS_URI},
            JWKS_URI: self.jwks,
        }[url]
        return MagicMock(status_code=200, text=json.dumps(body))

    @staticmethod
    def _claims(**overrides):
        claims = {'iss': ISSUER, 'azp': CLIENT_ID, 'sub': 'jdoe', 'jti': 'abc',
                  'iat': int(time.time()), 'exp': int(time.time()) + 300,
                  'roles': ['administrator']}
        claims.update(overrides)
        return claims

    def _sign(self, claims, alg='RS256', kid='rsa-1'):
        signing_input = f"{_b64_json({'alg': alg, 'kid': kid})}.{_b64_json(claims)}"
        if alg == 'ES256':
            der = self.ec_key.sign(signing_input.encode(), ec.ECDSA(hashes.SHA256()))
            r, s = decode_dss_signature(der)
            signature = r.to_bytes(32, 'big') + s.to_bytes(32, 'big')
        else:
            signature = self.rsa_key.sign(signing_input.encode(), padding.PKCS1v15(),
                                          hashes.SHA256())
        return f'{signing_input}.{_b64(signature)}'

    def test_valid_rs256_token(self):
        self.assertEqual(OAuth2.verify_token(self._sign(self._claims()))['sub'], 'jdoe')

    def test_valid_es256_token(self):
        token = self._sign(self._claims(), alg='ES256', kid='ec-1')
        self.assertEqual(OAuth2.verify_token(token)['sub'], 'jdoe')

    def test_audience_claim_accepted(self):
        token = self._sign(self._claims(azp='other', aud=['account', CLIENT_ID]))
        self.assertEqual(OAuth2.verify_token(token)['sub'], 'jdoe')

    def test_jwks_is_cached(self):
        OAuth2.verify_token(self._sign(self._claims()))
        OAuth2.verify_token(self._sign(self._claims()))
        self.assertEqual(self.mock_get.call_count, 2)

    def test_unsigned_token_rejected(self):
        token = f"{_b64_json({'alg': 'none'})}.{_b64_json(self._claims())}."
        with self.assertRaises(InvalidAlgorithmError):
            OAuth2.verify_token(token)

    def test_hs256_token_rejected(self):
        token = f"{_b64_json({'alg': 'HS256'})}.{_b64_json(self._claims())}.c2ln"
        with self.assertRaises(InvalidAlgorithmError):
            OAuth2.verify_token(token)

    def test_tampered_payload_rejected(self):
        header, _, signature = self._sign(self._claims(roles=['read-only'])).split('.')
        with self.assertRaises(InvalidTokenError):
            OAuth2.verify_token(f'{header}.{_b64_json(self._claims())}.{signature}')

    def test_algorithm_key_type_mismatch_rejected(self):
        with self.assertRaises(InvalidAlgorithmError):
            OAuth2.verify_token(self._sign(self._claims(), kid='ec-1'))

    def test_unknown_key_rejected(self):
        with self.assertRaises(InvalidTokenError):
            OAuth2.verify_token(self._sign(self._claims(), kid='unknown'))

    def test_wrong_issuer_rejected(self):
        with self.assertRaises(InvalidTokenError):
            OAuth2.verify_token(self._sign(self._claims(iss='https://other.example.com')))

    def test_wrong_audience_rejected(self):
        with self.assertRaises(InvalidTokenError):
            OAuth2.verify_token(self._sign(self._claims(azp='other', aud='account')))

    def test_expired_token_rejected(self):
        with self.assertRaises(ExpiredSignatureError):
            OAuth2.verify_token(self._sign(self._claims(exp=int(time.time()) - 10)))

    def test_rejected_without_oauth2_proxy(self):
        self.orch.services.list.return_value = ([], 0)
        with self.assertRaises(InvalidTokenError):
            OAuth2.verify_token(self._sign(self._claims()))
        self.mock_get.assert_not_called()

    @patch('dashboard.services.auth.oauth2.cherrypy')
    def test_get_user_rejects_unsigned_token(self, mock_cherrypy):
        mock_cherrypy.request = MagicMock(spec=[])
        token = f"{_b64_json({'alg': 'none'})}.{_b64_json(self._claims())}."
        self.assertIsNone(OAuth2.get_user(token))

    def test_jwt_manager_rejects_unsigned_token_in_oauth2_mode(self):
        token = f"{_b64_json({'alg': 'none'})}.{_b64_json(self._claims(sub='admin'))}."
        with patch.object(mgr, 'SSO_DB', MagicMock(protocol=AuthType.OAUTH2)):
            with self.assertRaises(InvalidAlgorithmError):
                JwtManager.decode(token, 'secret')
            payload = JwtManager.decode(self._sign(self._claims()), 'secret')
        self.assertEqual(payload['username'], 'jdoe')
