from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.test import override_settings
from django.utils import timezone
from decimal import Decimal
from datetime import timedelta
from unittest.mock import patch

from bnpl.models import BNPLAccount
from marketplace.models import MerchantProfile
from orders.models import IncomingCallSession, Order
from payments.models import (
    AIWallet,
    AIWalletTransaction,
    Payment,
)
from payments.ai_wallet import calculate_ai_call_charge, settle_call_usage
from orders.voice_integration import normalize_kenyan_phone_number
from payments.views import (
    MpesaIntegrationError,
    MpesaSTKPushView,
    get_order_payment_progress,
    release_expired_boost_checkout,
)
from rest_framework.test import APIClient
from services.models import Service
from users.models import Location

User = get_user_model()


class PaymentProgressTests(TestCase):
    def setUp(self):
        self.location = Location.objects.create(name='Test Location')
        self.customer = User.objects.create_user(
            username='customer_user',
            email='customer@example.com',
            password='secret123',
            role='customer',
            phone='+254712345678',
        )
        self.service = Service.objects.create(
            name='Laundry Delivery',
            description='Test service',
            price=Decimal('1000.00'),
        )

    def test_payment_progress_uses_discounted_total_when_offer_applied(self):
        order = Order.objects.create(
            user=self.customer,
            pickup_address='Main Road',
            dropoff_address='Gate B',
            status='pending_payment',
            price=Decimal('1000.00'),
            actual_price=Decimal('500.00'),
            service_location=self.location,
        )
        order.services.add(self.service)

        Payment.objects.create(
            user=self.customer,
            order_id=order.id,
            amount=Decimal('200.00'),
            phone_number='+254712345678',
            provider='mpesa',
            status='success',
        )

        total, paid, remaining = get_order_payment_progress(order)

        self.assertEqual(total, Decimal('500.00'))
        self.assertEqual(paid, Decimal('200.00'))
        self.assertEqual(remaining, Decimal('300.00'))

    def test_expired_boost_checkout_releases_reserved_credit_once(self):
        account = BNPLAccount.objects.create(
            user=self.customer,
            phone_number='+254712345678',
            credit_limit=Decimal('500.00'),
            current_balance=Decimal('100.00'),
        )
        boost_payment = Payment.objects.create(
            user=self.customer,
            amount=Decimal('100.00'),
            phone_number='+254712345678',
            provider='bnpl',
            status=Payment.STATUS_SUCCESS,
        )
        stk_payment = Payment.objects.create(
            user=self.customer,
            amount=Decimal('50.00'),
            phone_number='+254712345678',
            provider='mpesa',
            provider_reference='ws_CO_expired',
            status=Payment.STATUS_INITIATED,
            initiated_at=timezone.now() - timedelta(minutes=16),
            raw_payload={
                'is_boost_checkout': True,
                'boost_payment_id': boost_payment.id,
                'boost_amount': 100.0,
            },
        )

        self.assertTrue(release_expired_boost_checkout(stk_payment))
        account.refresh_from_db()
        boost_payment.refresh_from_db()
        stk_payment.refresh_from_db()
        self.assertEqual(account.current_balance, Decimal('0.00'))
        self.assertEqual(boost_payment.status, Payment.STATUS_FAILED)
        self.assertEqual(stk_payment.status, Payment.STATUS_FAILED)
        self.assertFalse(release_expired_boost_checkout(stk_payment))


class PaymentEndpointTests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            username='payment_customer',
            password='secret123',
            role='customer',
            phone='0712345678',
        )
        self.order = Order.objects.create(
            user=self.customer,
            pickup_address='Main Road',
            dropoff_address='Gate B',
            price=Decimal('1000.00'),
        )
        self.client = APIClient()

    def test_mpesa_payment_links_to_order_primary_key(self):
        with (
            self.settings(MPESA_CONSUMER_KEY='test-key', MPESA_CONSUMER_SECRET='test-secret'),
            patch('payments.views.MpesaSTKPushView._get_access_token', return_value='test-token'),
            patch(
                'payments.views.MpesaSTKPushView._initiate_stk_push',
                return_value={'CheckoutRequestID': 'ws_CO_test'},
            ),
        ):
            response = self.client.post(
                '/payments/mpesa/stk-push/',
                {
                    'amount': 1000,
                    'phone': '0712345678',
                    'order_id': self.order.code,
                },
                format='json',
            )

        self.assertEqual(response.status_code, 200)
        payment = Payment.objects.get(provider_reference='ws_CO_test')
        self.assertEqual(payment.order_id, self.order.id)
        self.assertEqual(payment.raw_payload['order_reference'], self.order.code)

    def test_boost_opt_in_returns_active_account(self):
        self.client.force_authenticate(user=self.customer)

        with patch('payments.views.notify_boost_opted_in'):
            response = self.client.post(
                '/payments/bnpl/opt_in/',
                {'phone_number': self.customer.phone},
                format='json',
            )

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.data['is_enrolled'])
        self.assertTrue(BNPLAccount.objects.get(user=self.customer).is_active)


class BillingPromptEndpointTests(TestCase):
    def setUp(self):
        self.merchant_user = User.objects.create_user(
            username='billing_merchant',
            password='secret123',
            role='merchant',
            phone='0712345678',
        )
        self.merchant = MerchantProfile.objects.create(
            user=self.merchant_user,
            merchant_username='billing-merchant',
            business_name='Northstar Electronics',
            phone='0712345678',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.merchant_user)

    def test_billing_prompt_uses_business_account_and_persists_optional_details(self):
        with (
            self.settings(MPESA_CONSUMER_KEY='test-key', MPESA_CONSUMER_SECRET='test-secret'),
            patch('payments.views.MpesaSTKPushView._get_access_token', return_value='test-token'),
            patch(
                'payments.views.MpesaSTKPushView._initiate_stk_push',
                return_value={'CheckoutRequestID': 'ws_CO_billing'},
            ) as initiate_stk_push,
        ):
            response = self.client.post(
                '/payments/mpesa/billing-prompt/',
                {
                    'phone': '0712345678',
                    'amount': 2500,
                    'details': 'Invoice 104 for television setup',
                },
                format='json',
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['business_name'], self.merchant.business_name)
        initiate_stk_push.assert_called_once_with(
            'test-token',
            2500,
            '254712345678',
            self.merchant.paybill_account_number,
            transaction_desc='Invoice 104 f',
        )
        payment = Payment.objects.get(provider_reference='ws_CO_billing')
        self.assertEqual(payment.user, self.merchant_user)
        self.assertEqual(payment.raw_payload['merchant_id'], self.merchant.id)
        self.assertTrue(payment.raw_payload['is_billing_prompt'])
        self.assertFalse(payment.raw_payload['is_game_wallet'])
        self.assertEqual(payment.raw_payload['details'], 'Invoice 104 for television setup')

    def test_billing_prompt_requires_a_merchant_profile(self):
        customer = User.objects.create_user(
            username='billing_customer',
            password='secret123',
            role='customer',
            phone='0712345679',
        )
        self.client.force_authenticate(user=customer)

        response = self.client.post(
            '/payments/mpesa/billing-prompt/',
            {'phone': '0712345678', 'amount': 100},
            format='json',
        )

        self.assertEqual(response.status_code, 403)


@override_settings(
    SAUTIKIT_API_BASE_URL='https://api.sautikit.com',
    SAUTIKIT_API_TOKEN='test-sautikit-api-token',
    SAUTIKIT_CACHE_NUMBER='+254700000000',
    VAPI_SERVER_SECRET='test-vapi-secret',
    CACHE_AI_RATE_KES_PER_MINUTE=Decimal('5'),
    CACHE_AI_MAX_CALL_SECONDS=900,
    VOICE_CONTEXT_REDIS_URL='',
    MPESA_CONSUMER_KEY='test-mpesa-key',
    MPESA_CONSUMER_SECRET='test-mpesa-secret',
)
class AIWalletTests(TestCase):
    def setUp(self):
        self.customer = User.objects.create_user(
            username=f'ai_customer_{timezone.now().timestamp()}',
            password='secret123',
            role='customer',
            phone='+254712345678',
        )
        self.session = IncomingCallSession.objects.create(
            sautikit_session_id='HD_ai_wallet_test',
            original_caller_number='+254712345678',
            caller_number_e164='+254712345678',
            caller_number_local='0712345678',
            called_number='+254700000000',
            client_dialed_number='+254700000000',
            direction='inbound',
            call_state='Bridged',
            call_status='active',
            is_active=True,
            call_started_at=timezone.now(),
            customer=self.customer,
            customer_lookup_status='complete',
            context_expires_at=timezone.now() + timedelta(minutes=15),
        )
        self.client = APIClient()
        self.client.credentials(
            HTTP_AUTHORIZATION='Bearer test-vapi-secret'
        )

    def test_wallet_balance_endpoint_requires_user_auth_and_returns_kes(self):
        wallet = AIWallet.objects.create(
            user=self.customer,
            balance=Decimal('125.50'),
        )
        self.client.credentials()
        self.client.force_authenticate(user=self.customer)

        response = self.client.get('/payments/ai-wallet/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['balance'], '125.50')
        self.assertEqual(response.data['currency'], 'KES')
        self.assertEqual(response.data['rate_kes_per_minute'], '5')
        self.assertEqual(wallet.balance, Decimal('125.50'))

    def test_voice_topup_requires_customer_confirmation_and_active_caller(self):
        response = self.client.post(
            '/payments/ai-wallet/voice-top-up/',
            {'amount': 100, 'phone_number': '+254712345678'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.data['error'],
            'customer_confirmation_required',
        )
        self.assertFalse(Payment.objects.filter(user=self.customer).exists())

    def test_voice_topup_uses_verified_registered_phone_and_dedupes_prompt(self):
        verified_phone = normalize_kenyan_phone_number('+254712345678')
        verified_did = normalize_kenyan_phone_number('+254700000000')
        with (
            patch(
                'payments.views.verify_sautikit_call',
                return_value=(verified_phone, verified_did),
            ),
            patch(
                'payments.views.MpesaSTKPushView._get_access_token',
                return_value='test-token',
            ),
            patch(
                'payments.views.MpesaSTKPushView._initiate_stk_push',
                return_value={'CheckoutRequestID': 'ws_CO_ai_topup'},
            ) as initiate_stk_push,
        ):
            first = self.client.post(
                '/payments/ai-wallet/voice-top-up/',
                {
                    'amount': 100,
                    'phone_number': '0712345678',
                    'customer_confirmed': True,
                },
                format='json',
            )
            duplicate = self.client.post(
                '/payments/ai-wallet/voice-top-up/',
                {
                    'amount': 100,
                    'customer_confirmed': True,
                },
                format='json',
            )

        self.assertEqual(first.status_code, 202)
        self.assertEqual(first.data['phone_number'], '254*****678')
        self.assertEqual(duplicate.status_code, 202)
        self.assertEqual(duplicate.data['status'], 'pending')
        initiate_stk_push.assert_called_once_with(
            'test-token',
            100,
            '254712345678',
            'CACHEAI',
            transaction_desc='Cache AI topup',
        )
        payment = Payment.objects.get(provider_reference='ws_CO_ai_topup')
        self.assertTrue(payment.raw_payload['is_ai_wallet_topup'])
        self.assertEqual(payment.user, self.customer)

    def test_voice_topup_rejects_an_arbitrary_phone(self):
        with patch(
            'payments.views.verify_sautikit_call',
            return_value=(
                normalize_kenyan_phone_number('+254712345678'),
                normalize_kenyan_phone_number('+254700000000'),
            ),
        ):
            response = self.client.post(
                '/payments/ai-wallet/voice-top-up/',
                {
                    'amount': 100,
                    'phone_number': '+254711111111',
                    'customer_confirmed': True,
                },
                format='json',
            )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.data['error'],
            'phone_number_must_match_verified_caller',
        )

    def test_mpesa_callback_credits_topup_once_after_provider_verification(self):
        payment = Payment.objects.create(
            user=self.customer,
            amount=Decimal('100'),
            phone_number='254712345678',
            provider='mpesa',
            provider_reference='ws_CO_ai_callback',
            status=Payment.STATUS_INITIATED,
            initiated_at=timezone.now(),
            raw_payload={
                'is_ai_wallet_topup': True,
                'sautikit_session_id': self.session.sautikit_session_id,
            },
        )
        callback = {
            'Body': {
                'stkCallback': {
                    'CheckoutRequestID': payment.provider_reference,
                    'ResultCode': 0,
                    'CallbackMetadata': {
                        'Item': [
                            {'Name': 'Amount', 'Value': 100},
                            {'Name': 'MpesaReceiptNumber', 'Value': 'ABC123'},
                            {'Name': 'PhoneNumber', 'Value': 254712345678},
                        ],
                    },
                },
            },
        }
        with patch.object(
            MpesaSTKPushView,
            '_query_transaction_status',
            return_value={'result_code': '0'},
        ) as query_status:
            first = APIClient().post(
                '/payments/mpesa/callback/',
                callback,
                format='json',
            )
            duplicate = APIClient().post(
                '/payments/mpesa/callback/',
                callback,
                format='json',
            )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(duplicate.status_code, 200)
        query_status.assert_called_once_with(payment.provider_reference)
        wallet = AIWallet.objects.get(user=self.customer)
        self.assertEqual(wallet.balance, Decimal('100'))
        self.assertEqual(
            AIWalletTransaction.objects.filter(payment=payment).count(),
            1,
        )
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.STATUS_SUCCESS)

    def test_mismatched_mpesa_callback_does_not_credit_wallet(self):
        payment = Payment.objects.create(
            user=self.customer,
            amount=Decimal('100'),
            phone_number='254712345678',
            provider='mpesa',
            provider_reference='ws_CO_ai_bad_callback',
            status=Payment.STATUS_INITIATED,
            initiated_at=timezone.now(),
            raw_payload={'is_ai_wallet_topup': True},
        )
        callback = {
            'Body': {
                'stkCallback': {
                    'CheckoutRequestID': payment.provider_reference,
                    'ResultCode': 0,
                    'CallbackMetadata': {
                        'Item': [
                            {'Name': 'Amount', 'Value': 200},
                            {'Name': 'MpesaReceiptNumber', 'Value': 'ABC123'},
                            {'Name': 'PhoneNumber', 'Value': 254712345678},
                        ],
                    },
                },
            },
        }

        response = APIClient().post(
            '/payments/mpesa/callback/',
            callback,
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(AIWallet.objects.filter(user=self.customer).exists())
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.STATUS_FAILED)

    def test_pending_ai_topup_callback_is_retried_and_credited(self):
        payment = Payment.objects.create(
            user=self.customer,
            amount=Decimal('100'),
            phone_number='254712345678',
            provider='mpesa',
            provider_reference='ws_CO_ai_pending_callback',
            status=Payment.STATUS_INITIATED,
            initiated_at=timezone.now(),
            raw_payload={'is_ai_wallet_topup': True},
        )
        callback = {
            'Body': {
                'stkCallback': {
                    'CheckoutRequestID': payment.provider_reference,
                    'ResultCode': 0,
                    'CallbackMetadata': {
                        'Item': [
                            {'Name': 'Amount', 'Value': 100},
                            {'Name': 'MpesaReceiptNumber', 'Value': 'ABC123'},
                            {'Name': 'PhoneNumber', 'Value': 254712345678},
                        ],
                    },
                },
            },
        }
        with patch.object(
            MpesaSTKPushView,
            '_query_transaction_status',
            return_value={'result_code': '1'},
        ):
            response = APIClient().post(
                '/payments/mpesa/callback/',
                callback,
                format='json',
            )

        self.assertEqual(response.status_code, 503)
        payment.refresh_from_db()
        self.assertEqual(
            payment.raw_payload['pending_ai_wallet_callback'],
            callback,
        )
        self.assertFalse(AIWallet.objects.filter(user=self.customer).exists())

        with (
            patch(
                'payments.management.commands.reconcile_ai_wallet.'
                'enforce_call_duration_limit',
                return_value=(0, 0),
            ),
            patch(
                'payments.management.commands.reconcile_ai_wallet.'
                'settle_pending_call_usage',
                return_value=(0, 0),
            ),
            patch.object(
                MpesaSTKPushView,
                '_query_transaction_status',
                return_value={'result_code': '0'},
            ),
        ):
            call_command('reconcile_ai_wallet')

        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.STATUS_SUCCESS)
        self.assertNotIn(
            'pending_ai_wallet_callback',
            payment.raw_payload,
        )
        self.assertEqual(
            AIWallet.objects.get(user=self.customer).balance,
            Decimal('100'),
        )
        self.assertEqual(
            AIWalletTransaction.objects.filter(payment=payment).count(),
            1,
        )

    def test_ai_topup_callback_saves_for_retry_when_provider_query_fails(self):
        payment = Payment.objects.create(
            user=self.customer,
            amount=Decimal('100'),
            phone_number='254712345678',
            provider='mpesa',
            provider_reference='ws_CO_ai_query_error',
            status=Payment.STATUS_INITIATED,
            initiated_at=timezone.now(),
            raw_payload={'is_ai_wallet_topup': True},
        )
        callback = {
            'Body': {
                'stkCallback': {
                    'CheckoutRequestID': payment.provider_reference,
                    'ResultCode': 0,
                    'CallbackMetadata': {
                        'Item': [
                            {'Name': 'Amount', 'Value': 100},
                            {'Name': 'MpesaReceiptNumber', 'Value': 'ABC123'},
                            {'Name': 'PhoneNumber', 'Value': 254712345678},
                        ],
                    },
                },
            },
        }
        with patch.object(
            MpesaSTKPushView,
            '_query_transaction_status',
            side_effect=MpesaIntegrationError('provider unavailable'),
        ):
            response = APIClient().post(
                '/payments/mpesa/callback/',
                callback,
                format='json',
            )

        self.assertEqual(response.status_code, 503)
        payment.refresh_from_db()
        self.assertEqual(
            payment.raw_payload['pending_ai_wallet_callback'],
            callback,
        )

    def test_call_duration_is_charged_proportionally_and_once_even_negative(self):
        self.assertEqual(
            calculate_ai_call_charge(90),
            (90, Decimal('7.50')),
        )
        self.session.is_active = False
        self.session.call_status = 'completed'
        self.session.call_ended_at = timezone.now()
        self.session.save(update_fields=[
            'is_active',
            'call_status',
            'call_ended_at',
        ])
        call_record = {
            'status': 'completed',
            'ended_at': timezone.now().isoformat(),
            'duration_seconds': 90,
        }
        verification_result = (
            call_record,
            normalize_kenyan_phone_number('+254712345678'),
            normalize_kenyan_phone_number('+254700000000'),
        )

        with patch(
            'payments.ai_wallet.get_sautikit_call_details',
            return_value=verification_result,
        ):
            self.assertTrue(settle_call_usage(self.session))
            self.assertTrue(settle_call_usage(self.session))

        wallet = AIWallet.objects.get(user=self.customer)
        self.assertEqual(wallet.balance, Decimal('-7.50'))
        self.assertEqual(
            AIWalletTransaction.objects.filter(
                call_session=self.session
            ).count(),
            1,
        )
        self.session.refresh_from_db()
        self.assertEqual(self.session.billed_duration_seconds, 90)
        self.assertEqual(self.session.usage_cost, Decimal('7.50'))
        self.assertIsNotNone(self.session.usage_settled_at)
