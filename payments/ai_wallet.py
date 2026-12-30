import logging
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import quote

import requests
from django.conf import settings
from django.db import DatabaseError, transaction
from django.utils import timezone

from orders.models import IncomingCallSession
from orders.voice_integration import (
    SautikitCallVerificationError,
    SautikitVerificationUnavailable,
    get_sautikit_call_details,
)
from payments.models import AIWallet, AIWalletTransaction


logger = logging.getLogger(__name__)


def _call_log_reference(session_id):
    import hashlib

    return hashlib.sha256(session_id.encode('utf-8')).hexdigest()[:12]


def calculate_ai_call_charge(duration_seconds):
    billable_seconds = min(
        max(int(duration_seconds), 0),
        settings.CACHE_AI_MAX_CALL_SECONDS,
    )
    charge = (
        settings.CACHE_AI_RATE_KES_PER_MINUTE
        * Decimal(billable_seconds)
        / Decimal(60)
    ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return billable_seconds, charge


def settle_call_usage(session):
    call, _caller, _destination = get_sautikit_call_details(session)
    call_status = str(call.get('status', '')).casefold()
    if not call.get('ended_at') and call_status not in {
        'completed',
        'failed',
        'ended',
    }:
        raise SautikitCallVerificationError(
            'Sautikit call has not reached a terminal state.'
        )

    duration = call.get('duration_seconds')
    if isinstance(duration, bool) or not isinstance(duration, (int, float)):
        raise SautikitVerificationUnavailable(
            'Sautikit call duration is unavailable.'
        )
    if duration < 0:
        raise SautikitVerificationUnavailable(
            'Sautikit returned an invalid call duration.'
        )
    billable_seconds, charge = calculate_ai_call_charge(duration)
    now = timezone.now()

    with transaction.atomic():
        locked_session = IncomingCallSession.objects.select_for_update(
        ).select_related('customer').get(pk=session.pk)
        if locked_session.usage_settled_at is not None:
            return True

        customer = locked_session.customer
        if (
            customer is None
            or locked_session.customer_lookup_status != 'complete'
        ):
            locked_session.billed_duration_seconds = billable_seconds
            locked_session.usage_cost = Decimal('0.00')
            locked_session.usage_settled_at = now
            locked_session.save(update_fields=[
                'billed_duration_seconds',
                'usage_cost',
                'usage_settled_at',
                'updated_at',
            ])
            return True

        wallet, _created = AIWallet.objects.get_or_create(user=customer)
        wallet = AIWallet.objects.select_for_update().get(pk=wallet.pk)
        if not AIWalletTransaction.objects.filter(
            call_session=locked_session
        ).exists():
            wallet.balance -= charge
            wallet.save(update_fields=['balance', 'updated_at'])
            AIWalletTransaction.objects.create(
                wallet=wallet,
                transaction_type=AIWalletTransaction.CALL_USAGE,
                amount=-charge,
                balance_after=wallet.balance,
                call_session=locked_session,
                description=(
                    f'AI call usage: {billable_seconds} seconds '
                    f'at KES {settings.CACHE_AI_RATE_KES_PER_MINUTE}/minute'
                ),
            )

        locked_session.billed_duration_seconds = billable_seconds
        locked_session.usage_cost = charge
        locked_session.usage_settled_at = now
        locked_session.save(update_fields=[
            'billed_duration_seconds',
            'usage_cost',
            'usage_settled_at',
            'updated_at',
        ])

    logger.info(
        'AI call usage settled call_ref=%s duration_seconds=%s amount=%s',
        _call_log_reference(session.sautikit_session_id),
        billable_seconds,
        charge,
    )
    return True


def settle_pending_call_usage(limit=50):
    sessions = IncomingCallSession.objects.filter(
        direction='inbound',
        is_active=False,
        call_ended_at__isnull=False,
        usage_settled_at__isnull=True,
        customer_lookup_status='complete',
    ).select_related('customer').order_by('call_ended_at')[:limit]
    settled = 0
    failed = 0
    for session in sessions:
        try:
            settled += int(settle_call_usage(session))
        except (SautikitCallVerificationError, SautikitVerificationUnavailable) as error:
            failed += 1
            logger.warning(
                'AI call settlement pending call_ref=%s reason=%s',
                _call_log_reference(session.sautikit_session_id),
                type(error).__name__,
            )
        except DatabaseError as error:
            failed += 1
            logger.exception(
                'AI call settlement database error call_ref=%s error_type=%s',
                _call_log_reference(session.sautikit_session_id),
                type(error).__name__,
            )
    return settled, failed


def enforce_call_duration_limit(limit=50):
    cutoff = timezone.now() - timedelta(
        seconds=settings.CACHE_AI_MAX_CALL_SECONDS
    )
    sessions = IncomingCallSession.objects.filter(
        direction='inbound',
        is_active=True,
        call_started_at__lte=cutoff,
    ).order_by('call_started_at')[:limit]
    hung_up = 0
    failed = 0
    for session in sessions:
        try:
            call, _caller, _destination = get_sautikit_call_details(session)
            call_status = str(call.get('status', '')).casefold()
            duration = call.get('duration_seconds')
            if call.get('ended_at') or call_status in {
                'completed',
                'failed',
                'ended',
            }:
                continue
            if (
                isinstance(duration, bool)
                or not isinstance(duration, (int, float))
                or duration < settings.CACHE_AI_MAX_CALL_SECONDS
            ):
                continue

            response = requests.post(
                f'{settings.SAUTIKIT_API_BASE_URL}/v1/calls/'
                f'{quote(session.sautikit_session_id, safe="")}/hangup',
                headers={
                    'Authorization': f'Bearer {settings.SAUTIKIT_API_TOKEN}',
                },
                timeout=(2, 4),
            )
            if response.status_code not in {200, 202}:
                raise SautikitVerificationUnavailable(
                    'Sautikit did not confirm the call hangup request.'
                )
            hung_up += 1
            logger.info(
                'AI call max duration enforced call_ref=%s',
                _call_log_reference(session.sautikit_session_id),
            )
        except (
            requests.RequestException,
            SautikitCallVerificationError,
            SautikitVerificationUnavailable,
        ) as error:
            failed += 1
            logger.warning(
                'AI call duration enforcement failed call_ref=%s reason=%s',
                _call_log_reference(session.sautikit_session_id),
                type(error).__name__,
            )
    return hung_up, failed
