# -*- coding: utf-8 -*-

import importlib
import logging
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

import cherrypy

from ... import mgr
from ...services.auth import AuthType, BaseAuth, SSOAuth, JwtManager
from ...tools import prepare_url_prefix
from ..access_control import Role, SYSTEM_ROLES, User
from .oidc import JwksCache, TokenError, verify_bound_access_token, verify_id_token

try:
    jmespath = importlib.import_module("jmespath")
except ModuleNotFoundError:
    jmespath = None  # type: ignore
    logging.error("Module 'jmespath' is not installed.")

logger = logging.getLogger(__name__)

_IDP_CACHE_TTL = 60
_idp_cache_lock = threading.Lock()
_idp_cache: Dict[str, Any] = {
    'fetched_at': 0.0,
    'issuer_url': None,
    'client_id': None,
    'ssl_verify': True,
}
_jwks_cache: Optional[JwksCache] = None
_jwks_cache_key: Optional[Tuple[str, bool]] = None


class OAuth2(SSOAuth):
    LOGIN_URL = 'auth/oauth2/login'
    LOGOUT_URL = 'auth/oauth2/logout'
    sso = True

    class OAuth2Config(BaseAuth.Config):
        roles_path: Optional[str]
        issuer_url: Optional[str]
        client_id: Optional[str]
        ssl_verify: Optional[bool]

    def __init__(self, roles_path=None, issuer_url=None, client_id=None, ssl_verify=None):
        self.roles_path = roles_path
        # Explicit overrides; None means "take from oauth2-proxy orch spec".
        self.issuer_url = issuer_url
        self.client_id = client_id
        self.ssl_verify = ssl_verify

    def get_roles_path(self):
        return self.roles_path

    @staticmethod
    def enabled():
        return mgr.get_module_option('sso_oauth2')

    def to_dict(self) -> 'OAuth2.OAuth2Config':
        return {
            'roles_path': self.roles_path,
            'issuer_url': self.issuer_url,
            'client_id': self.client_id,
            'ssl_verify': self.ssl_verify,
        }

    @classmethod
    def from_dict(cls, s_dict: Optional[Dict[str, Any]]) -> 'OAuth2':
        if not isinstance(s_dict, dict):
            s_dict = {}
        return OAuth2(
            roles_path=s_dict.get('roles_path'),
            issuer_url=s_dict.get('issuer_url'),
            client_id=s_dict.get('client_id'),
            ssl_verify=s_dict.get('ssl_verify'),
        )

    @classmethod
    def get_auth_name(cls):
        return cls.__name__.lower()

    @classmethod
    def _oauth2_config(cls) -> 'OAuth2':
        try:
            return mgr.SSO_DB.oauth2
        except AttributeError:
            cfg = mgr.SSO_DB.config
            return cfg if isinstance(cfg, OAuth2) else OAuth2()

    @classmethod
    def _read_orch_spec(cls) -> Dict[str, Any]:
        from ..orchestrator import OrchClient

        try:
            orch = OrchClient.instance()
            services = orch.services.get('oauth2-proxy')
            if not services:
                raise cherrypy.HTTPError(
                    500, 'OAuth2 SSO misconfigured: oauth2-proxy service not found'
                )
            if isinstance(services, list):
                spec = services[0].spec
            else:
                spec = services.spec
        except cherrypy.HTTPError:
            raise
        except Exception as exc:
            logger.error('Failed to resolve oauth2-proxy settings: %s', exc)
            raise cherrypy.HTTPError(
                500,
                'OAuth2 SSO misconfigured: cannot read oauth2-proxy settings from orchestrator'
            ) from exc

        issuer_url = getattr(spec, 'oidc_issuer_url', None)
        client_id = getattr(spec, 'client_id', None)
        ssl_insecure = bool(getattr(spec, 'ssl_insecure_skip_verify', False))
        if not issuer_url or not client_id:
            raise cherrypy.HTTPError(
                500, 'OAuth2 SSO misconfigured: oauth2-proxy missing issuer or client_id'
            )
        return {
            'issuer_url': issuer_url.rstrip('/'),
            'client_id': client_id,
            'ssl_verify': not ssl_insecure,
        }

    @classmethod
    def resolve_idp_settings(cls) -> Dict[str, Any]:
        """
        Resolve issuer_url, client_id, ssl_verify.

        Explicit OAuth2 overrides win; otherwise values come from the
        oauth2-proxy orchestrator spec (cached 60s).
        """
        cfg = cls._oauth2_config()
        now = time.time()

        need_orch = (
            cfg.issuer_url is None
            or cfg.client_id is None
            or cfg.ssl_verify is None
        )
        orch: Dict[str, Any] = {}
        if need_orch:
            with _idp_cache_lock:
                cache_hit = (
                    _idp_cache['issuer_url']
                    and now - _idp_cache['fetched_at'] < _IDP_CACHE_TTL
                )
                if cache_hit:
                    orch = {
                        'issuer_url': _idp_cache['issuer_url'],
                        'client_id': _idp_cache['client_id'],
                        'ssl_verify': _idp_cache['ssl_verify'],
                    }
            if not orch:
                orch = cls._read_orch_spec()
                with _idp_cache_lock:
                    _idp_cache.update(fetched_at=now, **orch)

        issuer_url = cfg.issuer_url.rstrip('/') if cfg.issuer_url else orch['issuer_url']
        client_id = cfg.client_id if cfg.client_id is not None else orch['client_id']
        ssl_verify = cfg.ssl_verify if cfg.ssl_verify is not None else orch['ssl_verify']
        return {
            'issuer_url': issuer_url,
            'client_id': client_id,
            'ssl_verify': ssl_verify,
        }

    @classmethod
    def effective_settings_with_sources(cls) -> Dict[str, Any]:
        """Return effective IdP settings and where each value comes from."""
        cfg = cls._oauth2_config()
        orch: Optional[Dict[str, Any]] = None
        try:
            orch = cls._read_orch_spec()
        except Exception:  # pylint: disable=broad-except
            orch = None

        def entry(override, orch_key):
            if override is not None:
                value = override.rstrip('/') if orch_key == 'issuer_url' and isinstance(
                    override, str) else override
                return {'value': value, 'source': 'override'}
            if orch and orch.get(orch_key) is not None:
                return {'value': orch[orch_key], 'source': 'oauth2-proxy'}
            return {'value': None, 'source': 'unset'}

        return {
            'roles_path': cfg.roles_path,
            'issuer_url': entry(cfg.issuer_url, 'issuer_url'),
            'client_id': entry(cfg.client_id, 'client_id'),
            'ssl_verify': entry(cfg.ssl_verify, 'ssl_verify'),
        }

    @classmethod
    def clear_idp_cache(cls) -> None:
        global _jwks_cache, _jwks_cache_key
        with _idp_cache_lock:
            _idp_cache.update(
                fetched_at=0.0, issuer_url=None, client_id=None, ssl_verify=True
            )
            _jwks_cache = None
            _jwks_cache_key = None

    @classmethod
    def get_jwks_cache(cls, issuer_url: str, ssl_verify: bool) -> JwksCache:
        global _jwks_cache, _jwks_cache_key
        key = (issuer_url.rstrip('/'), ssl_verify)
        if _jwks_cache is None or _jwks_cache_key != key:
            _jwks_cache = JwksCache(issuer_url, ssl_verify=ssl_verify)
            _jwks_cache_key = key
        return _jwks_cache

    @classmethod
    # pylint: disable=protected-access
    def get_id_token(cls, request: cherrypy._ThreadLocalProxy) -> Optional[str]:
        """Read the ID token only from the trusted X-Id-Token proxy header."""
        raw = request.headers.get('X-Id-Token')
        if not raw:
            return None
        if raw.lower().startswith('bearer '):
            return raw.split(' ', 1)[1].strip() or None
        return raw.strip() or None

    @classmethod
    # pylint: disable=protected-access
    def get_access_token(cls, request: cherrypy._ThreadLocalProxy) -> Optional[str]:
        return request.headers.get('X-Access-Token') or None

    @classmethod
    def resolve_roles_from_claims(cls, claims: Dict[str, Any]) -> List[Role]:
        """Legacy role resolution (roles_path / Keycloak heuristics / roles claim)."""
        roles: List[str] = []
        roles_path = getattr(mgr.SSO_DB.config, 'roles_path', None)

        if jmespath and roles_path:
            logger.debug("Using 'roles_path' to fetch roles")
            roles = jmespath.search(roles_path, claims) or []
        elif 'resource_access' in claims or 'realm_access' in claims:
            if not jmespath:
                raise cherrypy.HTTPError(
                    500, "Module 'jmespath' is required for OAuth2 role mapping"
                )
            logger.debug("Using 'resource_access' or 'realm_access' to fetch roles")
            roles = jmespath.search(
                "resource_access.*[?@!='account'].roles[] || realm_access.roles[]",
                claims) or []
        elif 'roles' in claims:
            logger.debug("Using 'roles' to fetch roles")
            roles = claims['roles']
            if isinstance(roles, str):
                roles = [roles]
        else:
            return []

        if isinstance(roles, str):
            roles = [roles]
        return Role.map_to_system_roles(roles or [])

    @classmethod
    def resolve_legacy_roles(
            cls,
            access_claims: Optional[Dict[str, Any]],
            id_claims: Dict[str, Any],
    ) -> List[Role]:
        """Evaluate legacy role extraction on access-token claims first, then ID token."""
        for claims in (access_claims, id_claims):
            if not claims:
                continue
            roles = cls.resolve_roles_from_claims(claims)
            if roles:
                return roles
        return []

    @classmethod
    def build_transient_user(
            cls,
            username: str,
            role_names: List[str],
            name: Optional[str] = None,
            email: Optional[str] = None,
    ) -> User:
        roles = set()
        for role_name in role_names:
            if role_name in SYSTEM_ROLES:
                roles.add(SYSTEM_ROLES[role_name])
                continue
            try:
                roles.add(mgr.ACCESS_CTRL_DB.get_role(role_name))
            except Exception:
                logger.debug('Skipping unknown role %r in SSO session', role_name)
        return User(
            username=username,
            password=None,
            name=name,
            email=email,
            roles=roles,
            last_update=0,
            enabled=True,
            pwd_update_required=False,
        )

    @classmethod
    def issue_sso_session_token(
            cls,
            id_claims: Dict[str, Any],
            roles: List[Role],
            issuer_url: str,
    ) -> str:
        username = id_claims['sub']
        display_name = (
            id_claims.get('name')
            or id_claims.get('preferred_username')
            or id_claims.get('email')
        )
        extra_claims = {
            'sso': 'oauth2',
            'idp': issuer_url.rstrip('/'),
            'roles': [r.name for r in roles],
        }
        if display_name:
            extra_claims['name'] = display_name
        return JwtManager.gen_token(username, extra_claims=extra_claims)

    @classmethod
    def verify_and_login(cls, id_token: str, access_token: Optional[str] = None) -> str:
        """Verify the ID token, resolve roles, and return a dashboard SSO session token."""
        settings = cls.resolve_idp_settings()
        jwks = cls.get_jwks_cache(settings['issuer_url'], settings['ssl_verify'])
        try:
            id_claims = verify_id_token(
                id_token,
                settings['issuer_url'],
                settings['client_id'],
                jwks,
            )
        except TokenError as exc:
            if exc.reason == 'expired':
                raise
            logger.warning('OIDC ID token verification failed: %s (%s)', exc.reason, exc)
            raise cherrypy.HTTPError(401, 'Invalid identity token') from exc

        access_claims = None
        if access_token:
            access_claims = verify_bound_access_token(
                access_token, id_claims, settings['issuer_url'], jwks
            )

        roles = cls.resolve_legacy_roles(access_claims, id_claims)
        return cls.issue_sso_session_token(id_claims, roles, settings['issuer_url'])

    @classmethod
    def get_login_redirect_url(cls) -> str:
        url_prefix = prepare_url_prefix(mgr.get_module_option('url_prefix', default=''))
        return f"{url_prefix}/#/login"

    @classmethod
    def get_oauth2_start_url(cls, retry: bool = False) -> str:
        url_prefix = prepare_url_prefix(mgr.get_module_option('url_prefix', default=''))
        rd = f'{url_prefix}/auth/oauth2/login'
        if retry:
            rd = f'{rd}?retry=1'
        return f'{url_prefix}/oauth2/start?rd={quote(rd, safe="")}'

    @classmethod
    def get_logout_redirect_url(cls, id_token: Optional[str] = None) -> str:
        url_prefix = prepare_url_prefix(mgr.get_module_option('url_prefix', default=''))
        sign_out = f'{url_prefix}/oauth2/sign_out'
        try:
            settings = cls.resolve_idp_settings()
            jwks = cls.get_jwks_cache(settings['issuer_url'], settings['ssl_verify'])
            discovery = jwks.get_discovery()
            end_session = discovery.get('end_session_endpoint')
            if not end_session:
                return sign_out
            # Build end-session URL from configured issuer only (never from token iss).
            parsed = urlparse(end_session)
            issuer_host = urlparse(settings['issuer_url']).netloc.lower()
            if parsed.netloc.lower() != issuer_host:
                logger.warning(
                    'Ignoring end_session_endpoint host %s (issuer host is %s)',
                    parsed.netloc, issuer_host
                )
                return sign_out
            params = [f"client_id={quote(settings['client_id'], safe='')}"]
            if id_token:
                params.append(f'id_token_hint={quote(id_token, safe="")}')
            sep = '&' if '?' in end_session else '?'
            end_session_url = f'{end_session}{sep}{"&".join(params)}'
            return f'{sign_out}?rd={quote(end_session_url, safe="")}'
        except Exception as exc:
            logger.warning('Logout discovery failed, falling back to sign_out: %s', exc)
            return sign_out

    @classmethod
    def configured_issuer(cls) -> Optional[str]:
        try:
            return cls.resolve_idp_settings()['issuer_url']
        except Exception:
            return None
