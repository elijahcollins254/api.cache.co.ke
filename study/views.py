from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import StudyWorkspace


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
