import re
from datetime import timedelta, timezone as datetime_timezone
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import quote

import requests
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from orders.models import Order
from users.models import User


class SautikitCallVerificationError(Exception):
    pass


class SautikitCallEndedError(SautikitCallVerificationError):
    pass


class SautikitVerificationUnavailable(Exception):
    pass


def normalize_kenyan_phone_number(value):
    if not isinstance(value, str):
        return None

    phone = value.strip()
    if not phone or not re.fullmatch(r'[0-9+().\-\s]+', phone):
        return None
    if phone.count('+') > 1 or ('+' in phone and not phone.lstrip().startswith('+')):
        return None

    digits = re.sub(r'\D', '', phone)
    if digits.startswith('2540') and len(digits) == 13:
        digits = '254' + digits[4:]
    elif len(digits) == 12 and digits.startswith('254') and digits[3] in {'1', '7'}:
        pass
    elif len(digits) == 10 and digits.startswith(('01', '07')):
        digits = '254' + digits[1:]
    else:
        return None

    return {
        'e164': '+' + digits,
        'local': '0' + digits[3:],
        'digits': digits,
    }


def phone_number_variants(normalized_number):
    if not normalized_number:
        return set()
    return {
        normalized_number['e164'],
        normalized_number['local'],
        normalized_number['digits'],
    }


def parse_sautikit_call_start_time(value):
    if not isinstance(value, str):
        return None
    parsed = parse_datetime(value)
    if parsed is None and len(value) > 11 and value[10] == '+':
        parsed = parse_datetime(value[:10] + 'T' + value[11:])
    if parsed is not None and timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, datetime_timezone.utc)
    return parsed


def get_sautikit_call_details(session):
    if not settings.SAUTIKIT_API_TOKEN or not settings.SAUTIKIT_CACHE_NUMBER:
        raise SautikitVerificationUnavailable(
            'Sautikit call verification is not configured.'
        )

    url = (
        f'{settings.SAUTIKIT_API_BASE_URL}/v1/calls/'
        f'{quote(session.sautikit_session_id, safe="")}'
    )
    try:
        response = requests.get(
            url,
            headers={'Authorization': f'Bearer {settings.SAUTIKIT_API_TOKEN}'},
            timeout=(2, 4),
        )
    except requests.RequestException as error:
        raise SautikitVerificationUnavailable(
            'Sautikit call verification request failed.'
        ) from error

    if response.status_code == 404:
        raise SautikitCallVerificationError(
            'Sautikit did not return the requested call.'
        )
    if response.status_code >= 500 or response.status_code in {401, 403}:
        raise SautikitVerificationUnavailable(
            'Sautikit call verification is unavailable.'
        )
    if response.status_code != 200:
        raise SautikitCallVerificationError(
            'Sautikit rejected the call verification request.'
        )

    try:
        call = response.json().get('call')
    except (ValueError, AttributeError) as error:
        raise SautikitVerificationUnavailable(
            'Sautikit returned an invalid call response.'
        ) from error
    if not isinstance(call, dict):
        raise SautikitVerificationUnavailable(
            'Sautikit returned an invalid call response.'
        )
    if (
        call.get('session_id') != session.sautikit_session_id
        or str(call.get('direction', '')).casefold() != 'inbound'
    ):
        raise SautikitCallVerificationError(
            'Sautikit call identity does not match the stored event.'
        )

    caller_number = normalize_kenyan_phone_number(call.get('remote_e164'))
    destination_number = normalize_kenyan_phone_number(call.get('local_e164'))
    expected_number = normalize_kenyan_phone_number(
        settings.SAUTIKIT_CACHE_NUMBER
    )
    stored_caller = normalize_kenyan_phone_number(
        session.caller_number_e164
    )
    stored_destinations = [
        number
        for number in (
            normalize_kenyan_phone_number(session.called_number),
            normalize_kenyan_phone_number(session.client_dialed_number),
        )
        if number
    ]

    if (
        not destination_number
        or not expected_number
        or (
            stored_caller
            and (
                not caller_number
                or caller_number['digits'] != stored_caller['digits']
            )
        )
        or destination_number['digits'] != expected_number['digits']
        or (
            stored_destinations
            and destination_number['digits']
            not in {number['digits'] for number in stored_destinations}
        )
    ):
        raise SautikitCallVerificationError(
            'Sautikit caller or destination does not match the stored event.'
        )

    return call, caller_number, destination_number


def verify_sautikit_call(session):
    call, caller_number, destination_number = get_sautikit_call_details(
        session
    )
    call_status = str(call.get('status', '')).casefold()
    if call.get('ended_at') or call_status in {'completed', 'failed', 'ended'}:
        raise SautikitCallEndedError('Sautikit reports that the call has ended.')
    if call_status not in {'ringing', 'answered', 'active', 'bridged'}:
        raise SautikitCallVerificationError(
            'Sautikit call is not in an active state.'
        )
    return caller_number, destination_number


def build_incoming_customer_context(session):
    variants = phone_number_variants(
        normalize_kenyan_phone_number(session.caller_number_e164)
    )
    if not variants:
        session.customer = None
        session.orders.clear()
        session.customer_lookup_status = 'invalid'
        session.save(update_fields=[
            'customer', 'customer_lookup_status', 'updated_at',
        ])
        return serialize_incoming_customer_context(session)

    customer = User.objects.filter(phone__in=variants).first()
    if customer is None:
        session.customer = None
        session.orders.clear()
        session.customer_lookup_status = 'not_found'
        session.save(update_fields=[
            'customer', 'customer_lookup_status', 'updated_at',
        ])
        return serialize_incoming_customer_context(session)

    matching_orders = Order.objects.filter(
        Q(user=customer) | Q(customer_phone__in=variants)
    ).select_related('service').prefetch_related('services').distinct()

    active_statuses = [
        value for value, _label in Order.STATUS_CHOICES
        if value not in {'delivered', 'cancelled'}
    ]
    active_orders = list(
        matching_orders.filter(status__in=active_statuses).order_by('-created_at')
    )
    recent_closed_orders = list(
        matching_orders.filter(
            status__in=['delivered', 'cancelled'],
            updated_at__gte=timezone.now() - timedelta(days=60),
        ).order_by('-updated_at')[:3]
    )
    orders = active_orders + recent_closed_orders

    session.customer = customer
    session.orders.set(orders)
    session.customer_lookup_status = 'complete'
    session.save(update_fields=[
        'customer', 'customer_lookup_status', 'updated_at',
    ])
    return serialize_incoming_customer_context(session)


def serialize_incoming_customer_context(session):
    lookup_status = session.customer_lookup_status
    customer = session.customer if lookup_status == 'complete' else None
    wallet_context = serialize_ai_wallet_context(session)
    order_context = []
    if customer is not None and wallet_context['ai_service_available']:
        orders = session.orders.select_related('service').prefetch_related(
            'services'
        ).order_by('-created_at')
        for order in orders:
            service_names = [service.name for service in order.services.all()]
            if not service_names and order.service_id:
                service_names = [order.service.name]
            order_context.append({
                'order_reference': order.code,
                'services': service_names,
                'status': order.get_actual_status_display(),
                'estimated_completion': (
                    order.estimated_delivery.isoformat()
                    if order.estimated_delivery else None
                ),
            })

    if lookup_status == 'complete' and customer:
        registration_status = 'registered'
    elif lookup_status == 'pending':
        registration_status = 'pending'
    elif lookup_status == 'failed':
        registration_status = 'lookup_failed'
    elif lookup_status == 'invalid':
        registration_status = 'caller_number_unavailable'
    else:
        registration_status = 'not_registered'

    return {
        'call_reference': session.sautikit_session_id,
        'context_created_at': (
            session.created_at.isoformat() if session.created_at else None
        ),
        'active_call_status': session.call_state or session.call_status,
        'customer_found': bool(customer),
        'customer_name': (
            customer.get_full_name().strip() or customer.username
            if customer else None
        ),
        'registered_phone_number': customer.phone if customer else None,
        'registration_status': registration_status,
        'lookup_status': lookup_status,
        'order_count': len(order_context),
        'orders': order_context,
        **wallet_context,
    }


def serialize_ai_wallet_context(session):
    customer = (
        session.customer
        if session.customer_lookup_status == 'complete'
        else None
    )
    wallet_context = {
        'wallet_balance': None,
        'current_call_estimated_cost': None,
        'estimated_balance_after_current_call': None,
        'estimated_seconds_until_balance_exhausted': None,
        'ai_usage_rate_kes_per_minute': str(
            settings.CACHE_AI_RATE_KES_PER_MINUTE
        ),
        'ai_service_available': False,
        'ai_service_status': (
            'customer_lookup_pending'
            if session.customer_lookup_status in {'pending', 'failed'}
            else 'customer_not_registered'
        ),
    }
    if customer:
        from payments.models import AIWallet

        balance = AIWallet.objects.filter(
            user=customer
        ).values_list('balance', flat=True).first()
        balance = balance if balance is not None else Decimal('0.00')
        elapsed_seconds = 0
        if session.call_started_at:
            elapsed_seconds = max(
                0,
                int((timezone.now() - session.call_started_at).total_seconds()),
            )
        billable_seconds = min(
            elapsed_seconds,
            settings.CACHE_AI_MAX_CALL_SECONDS,
        )
        current_cost = (
            settings.CACHE_AI_RATE_KES_PER_MINUTE
            * Decimal(billable_seconds)
            / Decimal(60)
        ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        balance_after_call = balance - current_cost
        remaining_seconds = max(
            0,
            int(
                (
                    balance
                    * Decimal(60)
                    / settings.CACHE_AI_RATE_KES_PER_MINUTE
                )
            ) - elapsed_seconds,
        ) if balance > 0 else 0
        wallet_context.update({
            'wallet_balance': str(balance.quantize(Decimal('0.01'))),
            'current_call_estimated_cost': str(current_cost),
            'estimated_balance_after_current_call': str(
                balance_after_call.quantize(Decimal('0.01'))
            ),
            'estimated_seconds_until_balance_exhausted': remaining_seconds,
            'ai_service_available': balance > 0,
            'ai_service_status': (
                'available' if balance > 0 else 'top_up_required'
            ),
        })

    return wallet_context
