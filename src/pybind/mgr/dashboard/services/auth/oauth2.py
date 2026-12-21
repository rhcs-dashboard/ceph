
import base64
import importlib
import json
import logging
import time
from typing import Any, Dict, List, Optional, Type
from urllib.parse import quote

import cherrypy
import requests
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from ... import mgr
from ...exceptions import ExpiredSignatureError, InvalidAlgorithmError, InvalidTokenError
from ...services.auth import BaseAuth, SSOAuth, decode_jwt_segment
from ...tools import prepare_url_prefix
from ..access_control import Role, User, UserAlreadyExists

try:
    jmespath = importlib.import_module("jmespath")
except ModuleNotFoundError:
    logging.error("Module 'jmespath' is not installed.")

logger = logging.getLogger(__name__)

JWT_HASHES = {
    'RS256': hashes.SHA256, 'RS384': hashes.SHA384, 'RS512': hashes.SHA512,
    'ES256': hashes.SHA256, 'ES384': hashes.SHA384, 'ES512': hashes.SHA512,
}
EC_CURVES: Dict[str, Type[ec.EllipticCurve]] = {
    'P-256': ec.SECP256R1, 'P-384': ec.SECP384R1, 'P-521': ec.SECP521R1,
}
JWKS_REFRESH_INTERVAL = 60


def _b64_to_int(value: str) -> int:
    return int.from_bytes(base64.urlsafe_b64decode(value + '=='), 'big')


class OAuth2(SSOAuth):
    LOGIN_URL = 'auth/oauth2/login'
    LOGOUT_URL = 'auth/oauth2/logout'
    sso = True

    _jwks: Dict[str, Any] = {}
    _jwks_issuer: Optional[str] = None
    _jwks_fetched_at = 0.0

    class OAuth2Config(BaseAuth.Config):
        roles_path: str

    def __init__(self, roles_path=None):
        self.roles_path = roles_path

    def get_roles_path(self):
        return self.roles_path

    @staticmethod
    def enabled():
        return mgr.get_module_option('sso_oauth2')

    def to_dict(self) -> 'OAuth2Config':
        return {
            'roles_path': self.roles_path
        }

    @classmethod
    def from_dict(cls, s_dict: OAuth2Config) -> 'OAuth2':
        try:
            return OAuth2(s_dict['roles_path'])
        except KeyError:
            return OAuth2({})

    @classmethod
    def get_auth_name(cls):
        return cls.__name__.lower()

    @classmethod
    # pylint: disable=protected-access
    def get_token(cls, request: cherrypy._ThreadLocalProxy) -> str:
        try:
            return request.cookie['token'].value
        except KeyError:
            return request.headers.get('X-Access-Token')

    @classmethod
    def set_token(cls, token: str):
        cherrypy.request.jwt = token
        cherrypy.request.jwt_payload = cls.get_token_payload()
        cherrypy.request.user = cls.get_user(token)

    @classmethod
    def get_token_payload(cls) -> Dict:
        try:
            return cherrypy.request.jwt_payload
        except AttributeError:
            pass
        try:
            return cls.verify_token(cherrypy.request.jwt)
        except AttributeError:
            return {}

    @classmethod
    def set_token_payload(cls, token):
        cherrypy.request.jwt_payload = cls.verify_token(token)

    @classmethod
    def get_user_roles(cls):
        roles: List[str] = []
        user_roles: List[Role] = []
        try:
            jwt_payload = cherrypy.request.jwt_payload
        except AttributeError:
            raise cherrypy.HTTPError(401)

        if jmespath and getattr(mgr.SSO_DB.config, 'roles_path', None):
            logger.debug("Using 'roles_path' to fetch roles")
            roles = jmespath.search(mgr.SSO_DB.config.roles_path, jwt_payload)
        # e.g Keycloak
        elif 'resource_access' in jwt_payload or 'realm_access' in jwt_payload:
            logger.debug("Using 'resource_access' or 'realm_access' to fetch roles")
            roles = jmespath.search(
                "resource_access.*[?@!='account'].roles[] || realm_access.roles[]",
                jwt_payload)
        elif 'roles' in jwt_payload:
            logger.debug("Using 'roles' to fetch roles")
            roles = jwt_payload['roles']
            if isinstance(roles, str):
                roles = [roles]
        else:
            raise cherrypy.HTTPError(403)
        user_roles = Role.map_to_system_roles(roles or [])
        return user_roles

    @classmethod
    def get_user(cls, token: str) -> Optional[User]:
        try:
            return cherrypy.request.user
        except AttributeError:
            try:
                cls.set_token_payload(token)
            except (InvalidTokenError, InvalidAlgorithmError, ExpiredSignatureError):
                logger.debug('Rejected OAuth2 token')
                return None
            cls._create_user()
        return cherrypy.request.user

    @classmethod
    def _create_user(cls):
        try:
            jwt_payload = cherrypy.request.jwt_payload
        except AttributeError:
            raise cherrypy.HTTPError()
        try:
            user = mgr.ACCESS_CTRL_DB.create_user(
                jwt_payload['sub'], None,
                jwt_payload.get('name', None), jwt_payload.get('email', None))
        except UserAlreadyExists:
            logger.debug("User already exists")
            user = mgr.ACCESS_CTRL_DB.get_user(jwt_payload['sub'])
        except KeyError as e:
            raise cherrypy.HTTPError(500, f'Invalid token payload: {e}')

        user.set_roles(cls.get_user_roles())
        # set user last update to token time issued
        user.last_update = jwt_payload.get('iat', 0)
        cherrypy.request.user = user

    @classmethod
    def reset_user(cls):
        try:
            mgr.ACCESS_CTRL_DB.delete_user(cherrypy.request.user.username)
            cherrypy.request.user = None
        except AttributeError:
            raise cherrypy.HTTPError()

    @classmethod
    def is_token_expired(cls, token: str) -> bool:
        try:
            payload = decode_jwt_segment(token.split(".")[1])
            return time.time() > payload.get('exp', 0)
        except Exception:
            raise cherrypy.HTTPError(500, 'Failed to verify session')

    @classmethod
    def get_oauth2_proxy_spec(cls) -> Dict:
        if mgr.get_module_option_ex('orchestrator', 'orchestrator') != 'cephadm':
            return {}
        from ..orchestrator import OrchClient
        orch = OrchClient.instance()
        if not orch.available():
            return {}
        services, _ = orch.services.list(service_type='oauth2-proxy')
        for service in services:
            spec = service.get('spec', {})
            if spec.get('oidc_issuer_url'):
                return spec
        return {}

    @classmethod
    def get_issuer_url(cls) -> Optional[str]:
        issuer = cls.get_oauth2_proxy_spec().get('oidc_issuer_url')
        return issuer.rstrip('/') if issuer else None

    @classmethod
    def _get_json(cls, url: str, msg: str) -> Dict:
        try:
            response = requests.get(url, timeout=10)
        except requests.exceptions.RequestException:
            raise cherrypy.HTTPError(500, message=msg)
        if response.status_code != 200:
            raise cherrypy.HTTPError(500, message=msg)
        return json.loads(response.text)

    @classmethod
    def get_openid_config(cls, iss, msg='Failed to logout: could not contact IDP'):
        return cls._get_json(f'{iss}/.well-known/openid-configuration', msg)

    @classmethod
    def _load_jwks(cls, issuer: str):
        msg = 'Failed to verify session: could not contact IDP'
        jwks_uri = cls.get_openid_config(issuer, msg).get('jwks_uri')
        if not jwks_uri:
            raise InvalidTokenError()
        keys = cls._get_json(jwks_uri, msg).get('keys', [])
        cls._jwks = {key['kid']: key for key in keys if 'kid' in key}
        cls._jwks_issuer = issuer
        cls._jwks_fetched_at = time.time()

    @classmethod
    def _get_signing_key(cls, issuer: str, kid: Optional[str]) -> Dict:
        if cls._jwks_issuer != issuer or (
                kid not in cls._jwks
                and time.time() - cls._jwks_fetched_at > JWKS_REFRESH_INTERVAL):
            cls._load_jwks(issuer)
        if kid is None:
            if len(cls._jwks) == 1:
                return next(iter(cls._jwks.values()))
            raise InvalidTokenError()
        try:
            return cls._jwks[kid]
        except KeyError:
            raise InvalidTokenError()

    @staticmethod
    def _verify_signature(jwk: Dict, alg: str, signing_input: bytes, signature: bytes):
        digest = JWT_HASHES[alg]()
        if alg.startswith('RS') and jwk.get('kty') == 'RSA':
            rsa_key = rsa.RSAPublicNumbers(
                _b64_to_int(jwk['e']), _b64_to_int(jwk['n'])).public_key()
            rsa_key.verify(signature, signing_input, padding.PKCS1v15(), digest)
        elif alg.startswith('ES') and jwk.get('kty') == 'EC' and jwk.get('crv') in EC_CURVES:
            curve = EC_CURVES[jwk['crv']]()
            ec_key = ec.EllipticCurvePublicNumbers(
                _b64_to_int(jwk['x']), _b64_to_int(jwk['y']), curve).public_key()
            half = len(signature) // 2
            der = encode_dss_signature(int.from_bytes(signature[:half], 'big'),
                                       int.from_bytes(signature[half:], 'big'))
            ec_key.verify(der, signing_input, ec.ECDSA(digest))
        else:
            raise InvalidAlgorithmError()

    @classmethod
    def verify_token(cls, token: str) -> Dict:
        spec = cls.get_oauth2_proxy_spec()
        issuer = (spec.get('oidc_issuer_url') or '').rstrip('/')
        client_id = spec.get('client_id')
        if not issuer or not client_id:
            raise InvalidTokenError()
        try:
            header_b64, payload_b64, signature_b64 = token.split('.')
            header = decode_jwt_segment(header_b64)
            payload = decode_jwt_segment(payload_b64)
            signature = base64.urlsafe_b64decode(signature_b64 + '==')
        except (ValueError, TypeError):
            raise InvalidTokenError()
        alg = header.get('alg')
        if alg not in JWT_HASHES:
            raise InvalidAlgorithmError()
        jwk = cls._get_signing_key(issuer, header.get('kid'))
        try:
            cls._verify_signature(jwk, alg, f'{header_b64}.{payload_b64}'.encode(), signature)
        except (InvalidSignature, KeyError, ValueError):
            raise InvalidTokenError()
        if str(payload.get('iss', '')).rstrip('/') != issuer:
            raise InvalidTokenError()
        audience = payload.get('aud', [])
        if isinstance(audience, str):
            audience = [audience]
        if client_id not in audience and payload.get('azp') != client_id:
            raise InvalidTokenError()
        exp = payload.get('exp')
        if not isinstance(exp, (int, float)) or time.time() > exp:
            raise ExpiredSignatureError()
        if 'sub' not in payload:
            raise InvalidTokenError()
        return payload

    @classmethod
    def get_login_redirect_url(cls, token) -> str:
        url_prefix = prepare_url_prefix(mgr.get_module_option('url_prefix', default=''))
        return f"{url_prefix}/#/login?access_token={token}"

    @classmethod
    def get_logout_redirect_url(cls) -> str:
        url_prefix = prepare_url_prefix(mgr.get_module_option('url_prefix', default=''))
        sign_out_url = f'{url_prefix}/oauth2/sign_out'
        issuer = cls.get_issuer_url()
        if not issuer:
            return sign_out_url
        end_session_url = cls.get_openid_config(issuer).get('end_session_endpoint')
        if not end_session_url:
            return sign_out_url
        return f'{sign_out_url}?rd={quote(end_session_url, safe="")}'
