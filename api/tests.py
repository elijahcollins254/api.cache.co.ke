from unittest.mock import Mock

from django.test import SimpleTestCase, TestCase

from api.admin_actions import make_boolean_status_actions
from bnpl.admin import BNPLAccountAdmin
from casino.admin import SpinAlgorithmConfigurationAdmin, activate_algorithm
from casino.models import SpinAlgorithmConfiguration
from marketplace.admin import ProductAdmin, ProductCategoryAdmin, ShopCategoryAdmin
from offers.admin import OfferAdmin, OfferNotificationSubscriptionAdmin
from riders.admin import RiderProfileAdmin
from services.admin import ServiceAdmin, ServiceCategoryAdmin
from subscriptions.admin import SubscriptionAdmin
from users.admin import LocationAdmin, UserAdmin


class BooleanStatusAdminActionTests(SimpleTestCase):
    def test_status_actions_update_the_configured_boolean_field(self):
        activate, deactivate = make_boolean_status_actions("active", "subscriptions")
        queryset = Mock()

        activate(None, None, queryset)
        queryset.update.assert_called_once_with(active=True)

        queryset.reset_mock()
        deactivate(None, None, queryset)
        queryset.update.assert_called_once_with(active=False)

    def test_registered_status_admins_offer_both_actions(self):
        admin_action_sets = (
            (LocationAdmin, "locations"),
            (UserAdmin, "users"),
            (BNPLAccountAdmin, "BNPL_accounts"),
            (ShopCategoryAdmin, "shop_categories"),
            (ProductCategoryAdmin, "product_categories"),
            (ProductAdmin, "products"),
            (ServiceCategoryAdmin, "service_categories"),
            (ServiceAdmin, "services"),
            (OfferAdmin, "offers"),
            (OfferNotificationSubscriptionAdmin, "offer_notification_subscriptions"),
            (RiderProfileAdmin, "rider_profiles"),
            (SubscriptionAdmin, "subscriptions"),
        )

        for model_admin, action_name in admin_action_sets:
            with self.subTest(model_admin=model_admin.__name__):
                registered_actions = {
                    action if isinstance(action, str) else action.__name__
                    for action in model_admin.actions
                }
                self.assertIn(f"activate_selected_{action_name}", registered_actions)
                self.assertIn(f"deactivate_selected_{action_name}", registered_actions)

        spin_actions = {
            action if isinstance(action, str) else action.__name__
            for action in SpinAlgorithmConfigurationAdmin.actions
        }
        self.assertIn("activate_algorithm", spin_actions)
        self.assertIn("deactivate_selected_algorithm_configurations", spin_actions)


class SpinAlgorithmAdminActionTests(TestCase):
    def test_activation_action_activates_one_configuration(self):
        current = SpinAlgorithmConfiguration.objects.create(
            name="Current algorithm",
            algorithm_key="balanced",
            is_active=True,
        )
        selected = SpinAlgorithmConfiguration.objects.create(
            name="Selected algorithm",
            algorithm_key="balanced",
        )
        model_admin = Mock()

        activate_algorithm(
            model_admin,
            Mock(),
            SpinAlgorithmConfiguration.objects.filter(pk=selected.pk),
        )

        current.refresh_from_db()
        selected.refresh_from_db()
        self.assertFalse(current.is_active)
        self.assertTrue(selected.is_active)
        model_admin.message_user.assert_called_once()

    def test_activation_action_rejects_multiple_configurations(self):
        current = SpinAlgorithmConfiguration.objects.create(
            name="Current algorithm",
            algorithm_key="balanced",
            is_active=True,
        )
        selected = SpinAlgorithmConfiguration.objects.create(
            name="Selected algorithm",
            algorithm_key="balanced",
        )
        model_admin = Mock()

        activate_algorithm(
            model_admin,
            Mock(),
            SpinAlgorithmConfiguration.objects.filter(pk__in=[current.pk, selected.pk]),
        )

        current.refresh_from_db()
        selected.refresh_from_db()
        self.assertTrue(current.is_active)
        self.assertFalse(selected.is_active)
        model_admin.message_user.assert_called_once()
