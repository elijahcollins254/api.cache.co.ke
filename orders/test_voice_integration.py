from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from orders.models import IncomingCallSession, Order
from orders.voice_integration import (
    SautikitCallVerificationError,
    SautikitVerificationUnavailable,
    normalize_kenyan_phone_number,
    verify_sautikit_call,
)
from payments.models import AIWallet
from users.models import User


class KenyanPhoneNormalizationTests(TestCase):
    def test_local_and_international_numbers_normalize_consistently(self):
        expected = '+254712345678'
        for value in ('0712345678', '254712345678', '+254712345678'):
            with self.subTest(value=value):
                self.assertEqual(
                    normalize_kenyan_phone_number(value)['e164'],
                    expected,
                )

    def test_invalid_numbers_are_rejected(self):
        for value in ('Private', '+14155550123', '1234567890'):
            with self.subTest(value=value):
                self.assertIsNone(normalize_kenyan_phone_number(value))


@override_settings(
    SAUTIKIT_API_BASE_URL='https://api.sautikit.com',
    SAUTIKIT_API_TOKEN='test-sautikit-api-token',
    SAUTIKIT_CACHE_NUMBER='+254700000000',
)
class SautikitCallVerificationTests(TestCase):
    def setUp(self):
        self.session = SimpleNamespace(
            sautikit_session_id='HD_provider_verify',
            caller_number_e164='+254712345678',
            called_number='+254700000000',
            client_dialed_number='+254700000000',
        )
        self.response = Mock(status_code=200)
        self.response.json.return_value = {
            'call': {
                'session_id': self.session.sautikit_session_id,
                'direction': 'inbound',
                'status': 'ringing',
                'remote_e164': '+254712345678',
                'local_e164': '+254700000000',
                'ended_at': None,
            },
        }

    def test_verifies_session_caller_and_destination_with_sautikit(self):
        with patch(
            'orders.voice_integration.requests.get',
            return_value=self.response,
        ) as get_call:
            caller, destination = verify_sautikit_call(self.session)

        self.assertEqual(caller['e164'], '+254712345678')
        self.assertEqual(destination['e164'], '+254700000000')
        self.assertEqual(
            get_call.call_args.args[0],
            'https://api.sautikit.com/v1/calls/HD_provider_verify',
        )
        self.assertEqual(
            get_call.call_args.kwargs['headers']['Authorization'],
            'Bearer test-sautikit-api-token',
        )
        self.assertEqual(get_call.call_args.kwargs['timeout'], (2, 4))

    def test_rejects_call_with_mismatched_caller(self):
        self.response.json.return_value['call']['remote_e164'] = (
            '+254711111111'
        )
        with patch(
            'orders.voice_integration.requests.get',
            return_value=self.response,
        ):
            with self.assertRaises(SautikitCallVerificationError):
                verify_sautikit_call(self.session)


@override_settings(
    SAUTIKIT_API_BASE_URL='https://api.sautikit.com',
    SAUTIKIT_API_TOKEN='test-sautikit-api-token',
    SAUTIKIT_CACHE_NUMBER='+254700000000',
    SAUTIKIT_WEBHOOK_SECRET='test-sautikit-secret',
    VAPI_SERVER_SECRET='test-vapi-secret',
    CACHE_CALL_CONTEXT_TTL=900,
    VOICE_CONTEXT_REDIS_URL='',
)
class CacheVoiceIntegrationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.webhook_url = reverse(
            'sautikit-call-events',
            kwargs={'webhook_secret': 'test-sautikit-secret'},
        )
        self.context_url = reverse('vapi-incoming-customer-context')
        self.client.credentials(
            HTTP_AUTHORIZATION='Bearer test-vapi-secret'
        )
        verify = patch(
            'orders.voice_views.verify_sautikit_call',
            return_value=(
                normalize_kenyan_phone_number('+254712345678'),
                normalize_kenyan_phone_number('+254700000000'),
            ),
        )
        verify.start()
        self.addCleanup(verify.stop)

    def create_event(self, session_id=None, phone='+254712345678'):
        session_id = session_id or f'HD_{uuid4().hex}'
        response = self.client.post(
            self.webhook_url,
            {
                'sessionId': session_id,
                'direction': 'Inbound',
                'callerNumber': phone,
                'clientDialedNumber': '+254700000000',
                'destinationNumber': '+254700000000',
                'callSessionState': 'Ringing',
                'callStartTime': '2026-12-29+10:00:00',
                'isActive': '1',
            },
            format='json',
        )
        return session_id, response

    def create_customer(self, phone='+254712345678'):
        return User.objects.create_user(
            username=f'voice_{uuid4().hex}',
            password='testpass123',
            first_name='Amina',
            last_name='Customer',
            phone=phone,
            role='customer',
        )

    def create_order(self, customer, status='requested'):
        return Order.objects.create(
            user=customer,
            status=status,
            pickup_address='Private address',
            dropoff_address='Private address',
            estimated_delivery=timezone.now() + timedelta(days=1),
        )

    def test_event_persists_normalized_caller_and_duplicate_is_idempotent(self):
        session_id, first = self.create_event(phone='0712345678')
        _, duplicate = self.create_event(
            session_id=session_id,
            phone='0712345678',
        )

        self.assertEqual(first.status_code, 202)
        self.assertTrue(duplicate.data['duplicate'])
        self.assertEqual(
            IncomingCallSession.objects.filter(
                sautikit_session_id=session_id
            ).count(),
            1,
        )
        session = IncomingCallSession.objects.get(
            sautikit_session_id=session_id
        )
        self.assertEqual(session.caller_number_e164, '+254712345678')
        self.assertEqual(session.customer_lookup_status, 'not_found')

    def test_vapi_returns_phone_matched_customer_order_context(self):
        customer = self.create_customer()
        AIWallet.objects.create(user=customer, balance=100)
        order = self.create_order(customer)
        self.create_event(phone='0712345678')

        response = self.client.post(self.context_url, {}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['customer_found'])
        self.assertEqual(response.data['registration_status'], 'registered')
        self.assertTrue(response.data['ai_service_available'])
        self.assertEqual(response.data['ai_service_status'], 'available')
        self.assertEqual(response.data['customer_name'], 'Amina Customer')
        self.assertEqual(response.data['order_count'], 1)
        self.assertEqual(
            response.data['orders'][0]['order_reference'],
            order.code,
        )
        self.assertEqual(response.data['orders'][0]['status'], 'Order Placed')
        self.assertNotIn('Private address', str(response.data))
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_non_positive_wallet_returns_top_up_only_without_orders(self):
        customer = self.create_customer()
        AIWallet.objects.create(user=customer, balance=-5)
        self.create_order(customer)
        self.create_event()

        response = self.client.post(self.context_url, {}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['registration_status'], 'registered')
        self.assertFalse(response.data['ai_service_available'])
        self.assertEqual(response.data['ai_service_status'], 'top_up_required')
        self.assertEqual(response.data['order_count'], 0)
        self.assertEqual(response.data['orders'], [])

    def test_current_call_remains_available_if_projected_balance_goes_negative(self):
        customer = self.create_customer()
        AIWallet.objects.create(user=customer, balance=Decimal('5'))
        order = self.create_order(customer)
        self.create_event()
        session = IncomingCallSession.objects.get(is_active=True)
        session.call_started_at = timezone.now() - timedelta(minutes=2)
        session.save(update_fields=['call_started_at'])

        response = self.client.post(self.context_url, {}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['ai_service_available'])
        self.assertEqual(response.data['ai_service_status'], 'available')
        self.assertLess(
            Decimal(response.data['estimated_balance_after_current_call']),
            0,
        )
        self.assertEqual(
            response.data['orders'][0]['order_reference'],
            order.code,
        )

    def test_unknown_customer_returns_no_fabricated_order(self):
        self.create_event(phone='+254711111111')

        response = self.client.post(self.context_url, {}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['registration_status'], 'not_registered')
        self.assertFalse(response.data['customer_found'])
        self.assertEqual(response.data['orders'], [])

    def test_existing_not_found_call_retries_customer_lookup(self):
        _, event_response = self.create_event()
        self.assertEqual(event_response.status_code, 202)
        customer = self.create_customer()
        AIWallet.objects.create(user=customer, balance=100)
        order = self.create_order(customer)

        response = self.client.post(self.context_url, {}, format='json')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['customer_found'])
        self.assertEqual(
            response.data['orders'][0]['order_reference'],
            order.code,
        )

    def test_no_active_call_returns_404(self):
        response = self.client.post(self.context_url, {}, format='json')

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.data['error'], 'no_active_call')
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_missing_vapi_bearer_is_rejected(self):
        self.client.credentials()

        response = self.client.post(self.context_url, {}, format='json')

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_two_active_calls_return_conflict_without_customer_data(self):
        self.create_event(phone='+254712345678')
        self.create_event(phone='+254711111111')

        response = self.client.post(self.context_url, {}, format='json')

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data['error'], 'ambiguous_active_calls')
        self.assertNotIn('orders', response.data)
        self.assertNotIn('customer_name', response.data)

    def test_call_ended_event_is_idempotent_and_older_start_cannot_reopen(self):
        session_id, _ = self.create_event()
        end_event = {
            'sessionId': session_id,
            'direction': 'Inbound',
            'callerNumber': '+254712345678',
            'callSessionState': 'Completed',
            'isActive': '0',
        }
        ended = self.client.post(
            self.webhook_url,
            end_event,
            format='json',
        )
        self.assertEqual(ended.status_code, 202)

        self.create_event(session_id=session_id)
        session = IncomingCallSession.objects.get(
            sautikit_session_id=session_id
        )
        self.assertFalse(session.is_active)
        self.assertEqual(session.call_status, 'completed')
        self.assertIsNotNone(session.call_ended_at)

    def test_expired_call_is_not_returned(self):
        self.create_event()
        session = IncomingCallSession.objects.get()
        session.context_expires_at = timezone.now() - timedelta(seconds=1)
        session.save(update_fields=['context_expires_at'])

        response = self.client.post(self.context_url, {}, format='json')

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.data['error'], 'no_active_call')
        session.refresh_from_db()
        self.assertFalse(session.is_active)
        self.assertEqual(session.call_status, 'expired')

    def test_provider_verification_outage_fails_closed(self):
        self.create_event()
        with patch(
            'orders.voice_views.verify_sautikit_call',
            side_effect=SautikitVerificationUnavailable(
                'provider unavailable'
            ),
        ):
            response = self.client.post(self.context_url, {}, format='json')

        self.assertEqual(response.status_code, 503)
        self.assertNotIn('orders', response.data)
        self.assertNotIn('customer_name', response.data)
