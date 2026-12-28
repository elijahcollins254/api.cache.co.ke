from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import StudyJournal, StudyWorkspace


class StudyWorkspaceView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        workspace = StudyWorkspace.objects.filter(user=request.user).first()
        if workspace is None:
            return Response({'data': None, 'updated_at': None})
        return Response({'data': workspace.data, 'updated_at': workspace.updated_at})

    def put(self, request):
        if len(request.body) > 2_000_000:
            return Response({'detail': 'Workspace is too large.'}, status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)

        data = request.data.get('data')
        if not isinstance(data, dict):
            return Response({'data': ['A workspace object is required.']}, status=status.HTTP_400_BAD_REQUEST)

        workspace, _ = StudyWorkspace.objects.update_or_create(
            user=request.user,
            defaults={'data': data},
        )
        return Response({'data': workspace.data, 'updated_at': workspace.updated_at})


class StudyJournalView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        journal = StudyJournal.objects.filter(user=request.user).first()
        return Response({'entries': journal.entries if journal else []})

    def put(self, request):
        if len(request.body) > 2_000_000:
            return Response({'detail': 'Journal is too large.'}, status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)

        entries = request.data.get('entries')
        if not isinstance(entries, list):
            return Response({'entries': ['A list of journal entries is required.']}, status=status.HTTP_400_BAD_REQUEST)

        required_fields = {
            'id': str,
            'title': str,
            'body': str,
            'createdAt': str,
            'updatedAt': str,
            'starred': bool,
        }
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict) or any(
                not isinstance(entry.get(field), expected_type)
                for field, expected_type in required_fields.items()
            ):
                return Response(
                    {'entries': [f'Entry {index + 1} has invalid or missing fields.']},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        journal, _ = StudyJournal.objects.update_or_create(
            user=request.user,
            defaults={'entries': entries},
        )
        return Response({'entries': journal.entries, 'updated_at': journal.updated_at})
