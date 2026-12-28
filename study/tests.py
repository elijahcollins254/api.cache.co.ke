from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APITestCase

from .models import StudyJournal, StudyWorkspace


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


class StudyJournalApiTests(APITestCase):
    def setUp(self):
        user_model = get_user_model()
        self.user = user_model.objects.create_user(username='journal-owner', password='test-password')
        self.other_user = user_model.objects.create_user(username='journal-other', password='test-password')
        self.url = reverse('study-journal')

    def test_journal_is_private_to_authenticated_user(self):
        entry = {
            'id': 'entry-1',
            'title': 'A thought',
            'body': 'Private writing',
            'createdAt': '2026-01-01T10:00:00.000Z',
            'updatedAt': '2026-01-01T10:00:00.000Z',
            'starred': False,
        }
        self.client.force_authenticate(self.user)

        response = self.client.put(self.url, {'entries': [entry]}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['entries'], [entry])
        self.assertEqual(StudyJournal.objects.count(), 1)

        self.client.force_authenticate(self.other_user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['entries'], [])

    def test_rejects_malformed_entries(self):
        self.client.force_authenticate(self.user)

        response = self.client.put(self.url, {'entries': [{'id': 'missing-fields'}]}, format='json')

        self.assertEqual(response.status_code, 400)
