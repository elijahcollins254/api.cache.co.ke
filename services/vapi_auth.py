import hmac
import json
import logging

from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed


logger = logging.getLogger('orders.voice_views')


class VapiServicePrincipal:
    is_authenticated = True
    is_anonymous = False


class VapiServerSecretAuthentication(BaseAuthentication):
    def authenticate(self, request):
        secret = settings.VAPI_SERVER_SECRET
        if not secret:
            logger.error(json.dumps({
                'event': 'vapi_authentication_unconfigured',
            }))
            raise AuthenticationFailed(
                'Vapi server authentication is not configured.'
            )

        scheme, separator, supplied_secret = request.headers.get(
            'Authorization', ''
        ).partition(' ')
        if (
            not separator
            or scheme.lower() != 'bearer'
            or not hmac.compare_digest(supplied_secret, secret)
        ):
            logger.warning(json.dumps({
                'event': 'vapi_authentication_rejected',
            }))
            raise AuthenticationFailed('Invalid server credentials.')

        logger.info(json.dumps({'event': 'vapi_authentication_succeeded'}))
        return VapiServicePrincipal(), None

    def authenticate_header(self, _request):
        return 'Bearer'
