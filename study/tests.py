from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APITestCase

from .models import StudyWorkspace


class StudyWorkspaceApiTests(APITestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(username='student-one', password='test-password')
        self.other_user = user_model.objects.create_user(username='student-two', password='test-password')
        self.url = reverse('study-workspace')

    def test_workspace_is_private_to_authenticated_user(self):
        self.client.force_authenticate(self.user)
        payload = {'pages': [{'id': 'semester', 'title': 'Semester 2'}], 'activePageId': 'semester'}

        response = self.client.put(self.url, {'data': payload}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['data'], payload)
        self.assertEqual(StudyWorkspace.objects.count(), 1)

        self.client.force_authenticate(self.other_user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data['data'])

    def test_rejects_non_object_workspace(self):
        self.client.force_authenticate(self.user)

        response = self.client.put(self.url, {'data': []}, format='json')

        self.assertEqual(response.status_code, 400)
