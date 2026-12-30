import hashlib
import hmac
import json
import logging
from datetime import timedelta

from django.conf import settings
from django.db import DatabaseError, transaction
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from services.vapi_auth import VapiServerSecretAuthentication
from orders.active_call_context import (
    get_active_incoming_sessions,
    get_cached_context,
    remove_active_context,
    store_active_context,
)
from orders.models import IncomingCallSession
from orders.voice_integration import (
    SautikitCallEndedError,
    SautikitCallVerificationError,
    SautikitVerificationUnavailable,
    build_incoming_customer_context,
    normalize_kenyan_phone_number,
    parse_sautikit_call_start_time,
    serialize_ai_wallet_context,
    serialize_incoming_customer_context,
    verify_sautikit_call,
)
from payments.ai_wallet import settle_call_usage
from payments.models import AIWallet
from users.models import format_phone_number


logger = logging.getLogger(__name__)
_ACTIVE_CALL_STATE_RANK = {
    'ringing': 0,
    'answered': 1,
    'active': 1,
    'bridged': 2,
}


def _log_voice_event(event, level=logging.INFO, **fields):
    logger.log(level, json.dumps({'event': event, **fields}, sort_keys=True))


def _call_log_reference(session_id):
    return hashlib.sha256(session_id.encode('utf-8')).hexdigest()[:12]


def _call_state_advances(current_state, incoming_state):
    current = current_state.casefold()
    incoming = incoming_state.casefold()
    if incoming == current or not current:
        return True
    if incoming not in _ACTIVE_CALL_STATE_RANK:
        return False
    if current not in _ACTIVE_CALL_STATE_RANK:
        return True
    return _ACTIVE_CALL_STATE_RANK[incoming] > _ACTIVE_CALL_STATE_RANK[current]


class SautikitCallEventsView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request, webhook_secret):
        expected_secret = settings.SAUTIKIT_WEBHOOK_SECRET
        if not expected_secret:
            return Response(
                {'detail': 'Sautikit webhook is not configured.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if not hmac.compare_digest(webhook_secret, expected_secret):
            return Response(
                {'detail': 'Not found.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        if not isinstance(request.data, dict):
            return Response(
                {'detail': 'Event payload must be a JSON object.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        event = request.data
        direction = event.get('direction')
        if not isinstance(direction, str) or not direction.strip():
            return Response(
                {'detail': 'direction is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if direction.strip().casefold() == 'outbound':
            _log_voice_event(
                'sautikit_outbound_event_ignored',
                direction='outbound',
            )
            return Response({'accepted': True, 'ignored': True})
        if direction.strip().casefold() != 'inbound':
            return Response(
                {'detail': 'Unsupported call direction.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        session_id = event.get('sessionId')
        if (
            not isinstance(session_id, str)
            or not session_id.strip()
            or len(session_id.strip()) > 100
        ):
            return Response(
                {'detail': 'A valid sessionId is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        session_id = session_id.strip()
        call_ref = _call_log_reference(session_id)

        original_caller = event.get('callerNumber')
        original_caller = (
            original_caller.strip()
            if isinstance(original_caller, str)
            else ''
        )
        normalized_caller = normalize_kenyan_phone_number(original_caller)
        called_number = event.get('destinationNumber')
        called_number = (
            called_number.strip()
            if isinstance(called_number, str)
            else ''
        )
        client_dialed_number = event.get('clientDialedNumber')
        client_dialed_number = (
            client_dialed_number.strip()
            if isinstance(client_dialed_number, str)
            else ''
        )
        call_state = event.get('callSessionState')
        call_state = call_state.strip()[:40] if isinstance(call_state, str) else ''
        normalized_state = call_state.casefold()
        active_value = str(event.get('isActive', '')).strip().lower()
        is_ended_event = (
            active_value in {'0', 'false'}
            or normalized_state in {'completed', 'failed'}
        )
        now = timezone.now()
        defaults = {
            'original_caller_number': original_caller[:40],
            'caller_number_e164': (
                normalized_caller['e164'] if normalized_caller else ''
            ),
            'caller_number_local': (
                normalized_caller['local'] if normalized_caller else ''
            ),
            'called_number': called_number[:40],
            'client_dialed_number': client_dialed_number[:40],
            'direction': 'inbound',
            'call_state': call_state,
            'call_status': (
                'failed'
                if normalized_state == 'failed'
                else 'completed' if is_ended_event
                else 'active'
                if normalized_state in {'answered', 'active', 'bridged'}
                else 'ringing'
            ),
            'is_active': not is_ended_event,
            'call_ended_at': now if is_ended_event else None,
            'call_started_at': (
                parse_sautikit_call_start_time(event.get('callStartTime'))
                or now
            ),
            'customer_lookup_status': (
                'pending' if normalized_caller else 'invalid'
            ),
            'context_expires_at': now + timedelta(
                seconds=settings.CACHE_CALL_CONTEXT_TTL
            ),
        }

        try:
            with transaction.atomic():
                session, created = IncomingCallSession.objects.get_or_create(
                    sautikit_session_id=session_id,
                    defaults=defaults,
                )
                session = IncomingCallSession.objects.select_for_update().get(
                    pk=session.pk
                )
                already_ended = (
                    session.call_ended_at is not None
                    or session.call_status in {'completed', 'failed', 'expired'}
                    or session.is_active is False
                )
                if is_ended_event:
                    session.is_active = False
                    session.call_status = defaults['call_status']
                    session.call_state = call_state or session.call_state
                    if session.call_ended_at is None:
                        session.call_ended_at = now
                    session.save(update_fields=[
                        'is_active',
                        'call_status',
                        'call_state',
                        'call_ended_at',
                        'updated_at',
                    ])
                    already_ended = True
                elif not already_ended:
                    if not session.original_caller_number and original_caller:
                        session.original_caller_number = original_caller[:40]
                    if not session.caller_number_e164 and normalized_caller:
                        session.caller_number_e164 = normalized_caller['e164']
                        session.caller_number_local = normalized_caller['local']
                        session.customer_lookup_status = 'pending'
                    if called_number:
                        session.called_number = called_number[:40]
                    if client_dialed_number:
                        session.client_dialed_number = client_dialed_number[:40]
                    if call_state and _call_state_advances(
                        session.call_state,
                        call_state,
                    ):
                        session.call_state = call_state
                        session.call_status = defaults['call_status']
                    session.is_active = True
                    if session.call_started_at is None:
                        session.call_started_at = defaults['call_started_at']
                    session.save(update_fields=[
                        'original_caller_number',
                        'caller_number_e164',
                        'caller_number_local',
                        'called_number',
                        'client_dialed_number',
                        'call_state',
                        'call_status',
                        'is_active',
                        'call_started_at',
                        'customer_lookup_status',
                        'updated_at',
                    ])
        except DatabaseError as error:
            _log_voice_event(
                'sautikit_session_persist_failed',
                logging.ERROR,
                call_ref=call_ref,
                error_type=type(error).__name__,
            )
            return Response(
                {'detail': 'Unable to save Sautikit call event.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        if already_ended:
            remove_active_context(session_id)
            if (
                session.customer_id
                and session.customer_lookup_status == 'complete'
                and session.usage_settled_at is None
            ):
                try:
                    settle_call_usage(session)
                except (
                    SautikitCallVerificationError,
                    SautikitVerificationUnavailable,
                    DatabaseError,
                ) as error:
                    _log_voice_event(
                        'ai_call_usage_settlement_pending',
                        logging.WARNING,
                        call_ref=call_ref,
                        error_type=type(error).__name__,
                    )
            _log_voice_event(
                'sautikit_call_ended',
                call_ref=call_ref,
                duplicate=not created,
            )
            return Response(
                {'accepted': True, 'duplicate': not created, 'ended': True},
                status=status.HTTP_202_ACCEPTED,
            )

        _log_voice_event(
            'sautikit_inbound_event_received',
            call_ref=call_ref,
            caller_number_valid=bool(session.caller_number_e164),
        )
        if session.customer_lookup_status in {'pending', 'failed'}:
            store_active_context(
                session,
                serialize_incoming_customer_context(session),
            )

        if (
            session.caller_number_e164
            and session.customer_lookup_status in {'pending', 'failed'}
        ):
            try:
                with transaction.atomic():
                    session = IncomingCallSession.objects.select_for_update(
                    ).get(pk=session.pk)
                    if (
                        session.is_active is True
                        and session.call_ended_at is None
                        and session.customer_lookup_status in {'pending', 'failed'}
                    ):
                        build_incoming_customer_context(session)
            except DatabaseError as error:
                _log_voice_event(
                    'sautikit_customer_lookup_failed',
                    logging.ERROR,
                    call_ref=call_ref,
                    error_type=type(error).__name__,
                )
                try:
                    IncomingCallSession.objects.filter(
                        pk=session.pk,
                        is_active=True,
                        call_ended_at__isnull=True,
                    ).update(
                        customer_lookup_status='failed',
                        updated_at=timezone.now(),
                    )
                except DatabaseError as status_error:
                    _log_voice_event(
                        'sautikit_lookup_failure_status_persist_failed',
                        logging.ERROR,
                        call_ref=call_ref,
                        error_type=type(status_error).__name__,
                    )

        try:
            session = IncomingCallSession.objects.select_related(
                'customer'
            ).prefetch_related(
                'orders__service',
                'orders__services',
            ).get(pk=session.pk)
            context = serialize_incoming_customer_context(session)
        except DatabaseError as error:
            _log_voice_event(
                'sautikit_context_serialization_failed',
                logging.ERROR,
                call_ref=call_ref,
                error_type=type(error).__name__,
            )
            return Response(
                {'accepted': True, 'duplicate': not created},
                status=status.HTTP_202_ACCEPTED,
            )
        store_active_context(session, context)
        _log_voice_event(
            'sautikit_session_persisted',
            call_ref=call_ref,
            duplicate=not created,
            lookup_status=session.customer_lookup_status,
        )
        return Response(
            {'accepted': True, 'duplicate': not created, 'ended': False},
            status=status.HTTP_202_ACCEPTED,
        )


class VapiIncomingCustomerContextView(APIView):
    authentication_classes = [VapiServerSecretAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response['Cache-Control'] = 'no-store'
        return response

    def post(self, _request):
        _log_voice_event('vapi_customer_context_request_authenticated')
        try:
            sessions = get_active_incoming_sessions()
        except DatabaseError as error:
            _log_voice_event(
                'vapi_active_call_lookup_failed',
                logging.ERROR,
                error_type=type(error).__name__,
            )
            return Response(
                {'error': 'active_call_lookup_unavailable'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        if not sessions:
            return Response(
                {'error': 'no_active_call'},
                status=status.HTTP_404_NOT_FOUND,
            )
        if len(sessions) > 1:
            _log_voice_event(
                'vapi_active_call_context_ambiguous',
                logging.WARNING,
                active_call_count=len(sessions),
            )
            return Response(
                {'error': 'ambiguous_active_calls'},
                status=status.HTTP_409_CONFLICT,
            )

        session = sessions[0]
        try:
            verify_sautikit_call(session)
        except SautikitCallEndedError:
            ended_at = timezone.now()
            try:
                IncomingCallSession.objects.filter(
                    pk=session.pk,
                    is_active=True,
                    call_ended_at__isnull=True,
                ).update(
                    is_active=False,
                    call_status='completed',
                    call_ended_at=ended_at,
                    updated_at=ended_at,
                )
            except DatabaseError as error:
                _log_voice_event(
                    'vapi_ended_call_update_failed',
                    logging.ERROR,
                    call_ref=_call_log_reference(session.sautikit_session_id),
                    error_type=type(error).__name__,
                )
                return Response(
                    {'error': 'active_call_lookup_unavailable'},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            remove_active_context(session.sautikit_session_id)
            return Response(
                {'error': 'no_active_call'},
                status=status.HTTP_404_NOT_FOUND,
            )
        except SautikitCallVerificationError as error:
            _log_voice_event(
                'vapi_call_verification_rejected',
                logging.WARNING,
                call_ref=_call_log_reference(session.sautikit_session_id),
                reason=type(error).__name__,
            )
            return Response(
                {'error': 'call_verification_failed'},
                status=status.HTTP_403_FORBIDDEN,
            )
        except SautikitVerificationUnavailable as error:
            _log_voice_event(
                'vapi_call_verification_unavailable',
                logging.ERROR,
                call_ref=_call_log_reference(session.sautikit_session_id),
                reason=type(error).__name__,
            )
            return Response(
                {'error': 'call_verification_unavailable'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        try:
            IncomingCallSession.objects.filter(
                pk=session.pk,
                is_active=True,
                call_ended_at__isnull=True,
            ).update(provider_verified_at=timezone.now())
            sessions = get_active_incoming_sessions()
        except DatabaseError as error:
            _log_voice_event(
                'vapi_active_call_recheck_failed',
                logging.ERROR,
                call_ref=_call_log_reference(session.sautikit_session_id),
                error_type=type(error).__name__,
            )
            return Response(
                {'error': 'active_call_lookup_unavailable'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if not sessions:
            return Response(
                {'error': 'no_active_call'},
                status=status.HTTP_404_NOT_FOUND,
            )
        if len(sessions) > 1:
            return Response(
                {'error': 'ambiguous_active_calls'},
                status=status.HTTP_409_CONFLICT,
            )
        if sessions[0].pk != session.pk:
            return Response(
                {'error': 'active_call_changed'},
                status=status.HTTP_409_CONFLICT,
            )
        session = sessions[0]

        if session.customer_lookup_status in {'not_found', 'pending', 'failed'}:
            try:
                with transaction.atomic():
                    session = IncomingCallSession.objects.select_for_update(
                    ).select_related('customer').get(pk=session.pk)
                    if (
                        session.is_active is not True
                        or session.call_ended_at is not None
                        or session.context_expires_at <= timezone.now()
                    ):
                        remove_active_context(session.sautikit_session_id)
                        return Response(
                            {'error': 'no_active_call'},
                            status=status.HTTP_404_NOT_FOUND,
                        )
                    if session.customer_lookup_status != 'invalid':
                        build_incoming_customer_context(session)
            except DatabaseError as error:
                _log_voice_event(
                    'vapi_customer_lookup_retry_failed',
                    logging.ERROR,
                    call_ref=_call_log_reference(session.sautikit_session_id),
                    error_type=type(error).__name__,
                )
                return Response(
                    {'error': 'customer_context_unavailable'},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )

        try:
            context = get_cached_context(session.sautikit_session_id)
            if (
                context is None
                or context.get('lookup_status') != session.customer_lookup_status
            ):
                session = IncomingCallSession.objects.select_related(
                    'customer'
                ).prefetch_related(
                    'orders__service',
                    'orders__services',
                ).get(pk=session.pk)
                context = serialize_incoming_customer_context(session)
                store_active_context(session, context)
        except DatabaseError as error:
            _log_voice_event(
                'vapi_active_context_read_failed',
                logging.ERROR,
                call_ref=_call_log_reference(session.sautikit_session_id),
                error_type=type(error).__name__,
            )
            return Response(
                {'error': 'active_context_unavailable'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        context['active_call_status'] = session.call_state or session.call_status
        wallet_context = serialize_ai_wallet_context(session)
        context.update(wallet_context)
        if not wallet_context['ai_service_available']:
            context['orders'] = []
            context['order_count'] = 0
        _log_voice_event(
            'vapi_customer_context_returned',
            customer_found=context['customer_found'],
            registration_status=context['registration_status'],
            order_count=context['order_count'],
        )
        return Response(context)
