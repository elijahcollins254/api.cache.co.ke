from django.urls import path

from .views import StudyWorkspaceView

urlpatterns = [
    path('workspace/', StudyWorkspaceView.as_view(), name='study-workspace'),
]
